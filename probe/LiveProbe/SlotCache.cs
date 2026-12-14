using System.Text;
/// <summary>
/// 1.0.11：slot 缓存 v6——持久化 Last/Peak 的 LiveField 描述符（不是扫描瞬间的冻结数值）。
/// 纯解析 / 重映射逻辑，不碰进程内存，--selftest 会覆盖。
///
/// 行格式：S \t obj \t mt \t marketOff \t ordersOff \t feed \t lastDesc \t peakDesc
/// lastDesc / peakDesc：
/// - 空：无字段
/// - @offset:kind：字段在 adapter 自身上（可在窄扫换地址后按相对偏移重挂）
/// - obj:mt:offset:kind：字段在子对象上（绝对地址；对象搬家后需完整 ClrMD 查找）
///
/// 旧 v5 及更早版本整文件丢弃（v5 末两列可能是冻结数值，不能当偏移读）。
/// </summary>
internal static class SlotCache
{
    internal const string Version = "v6";

    internal static string FormatField(LiveField? maybe, ulong slotObj)
    {
        if (maybe is not LiveField f || f.Obj == 0 || f.Mt == 0 || f.Offset < 8 || f.Kind == 0)
            return "";
        if (f.Obj == slotObj)
            return $"@{f.Offset}:{f.Kind}";
        return $"{f.Obj}:{f.Mt}:{f.Offset}:{f.Kind}";
    }

    /// <summary>
    /// 解析描述符。旧版裸数字（冻结 last/peak）一律当作无效，返回 null。
    /// </summary>
    internal static LiveField? ParseField(string? text, ulong slotObj, ulong slotMt)
    {
        if (string.IsNullOrWhiteSpace(text))
            return null;
        text = text.Trim();
        // 相对：@offset:kind（字段在本 slot 的 adapter 上）
        if (text.StartsWith('@'))
        {
            var body = text[1..].Split(':');
            if (body.Length != 2)
                return null;
            if (!int.TryParse(body[0], out int offset) || offset < 8)
                return null;
            if (!byte.TryParse(body[1], out byte kind) || kind is < 1 or > 5)
                return null;
            if (slotObj == 0 || slotMt == 0)
                return null;
            return new LiveField(slotObj, slotMt, offset, kind);
        }
        // 绝对：obj:mt:offset:kind —— 恰好 4 段；拒绝旧版裸数字或多段杂讯
        var parts = text.Split(':');
        if (parts.Length != 4)
            return null;
        if (!ulong.TryParse(parts[0], out ulong obj) || obj == 0)
            return null;
        if (!ulong.TryParse(parts[1], out ulong mt) || mt == 0)
            return null;
        if (!int.TryParse(parts[2], out int absOff) || absOff < 8)
            return null;
        if (!byte.TryParse(parts[3], out byte absKind) || absKind is < 1 or > 5)
            return null;
        return new LiveField(obj, mt, absOff, absKind);
    }

    internal static bool TrySlot(string[] part, out Slot slot)
    {
        slot = default;
        if (part.Length < 4)
            return false;
        if (!ulong.TryParse(part[0], out ulong obj) || !ulong.TryParse(part[1], out ulong mt))
            return false;
        if (!int.TryParse(part[2], out int market) || !int.TryParse(part[3], out int orders))
            return false;
        string feed = part.Length >= 5 && FeedName.LooksLikeFeed(part[4]) ? part[4] : "";
        LiveField? last = part.Length >= 6 ? ParseField(part[5], obj, mt) : null;
        LiveField? peak = part.Length >= 7 ? ParseField(part[6], obj, mt) : null;
        slot = new Slot(obj, mt, market, orders, feed, last, peak);
        return true;
    }

    internal static ScanResult Parse(string[] lines, int pid, long start)
    {
        if (lines.Length < 2 || lines[0] != Version)
            return ScanResult.Empty;
        var head = lines[1].Split('\t');
        if (head.Length < 7 || head[0] != pid.ToString() || head[1] != start.ToString())
            return ScanResult.Empty;
        if (!ulong.TryParse(head[2], out ulong mt))
            return ScanResult.Empty;
        if (!int.TryParse(head[3], out int market) || !int.TryParse(head[4], out int orders))
            return ScanResult.Empty;
        if (!int.TryParse(head[5], out int level) || !int.TryParse(head[6], out int visible))
            return ScanResult.Empty;
        var shape = new Shape(mt, market, orders, level, visible);
        var ranges = new List<(ulong, ulong)>();
        var slots = new List<Slot>();
        for (int i = 2; i < lines.Length; i++)
        {
            var part = lines[i].Split('\t');
            if (part.Length >= 3 && part[0] == "R"
                && ulong.TryParse(part[1], out ulong rangeStart)
                && ulong.TryParse(part[2], out ulong rangeEnd)
                && rangeEnd > rangeStart)
            {
                ranges.Add((rangeStart, rangeEnd));
                continue;
            }
            if (part.Length >= 5 && part[0] == "S" && TrySlot(part[1..], out var slot))
                slots.Add(slot);
        }
        return new ScanResult(slots, shape, ranges);
    }

    /// <summary>
    /// 缓存里是否有挂在子对象上的 LiveField（窄扫换地址后无法按相对偏移重挂）。
    /// </summary>
    internal static bool HasChildLiveField(IEnumerable<Slot> slots)
    {
        foreach (var s in slots)
        {
            if (s.Last is LiveField lf && lf.Obj != s.Obj)
                return true;
            if (s.Peak is LiveField pf && pf.Obj != s.Obj)
                return true;
        }
        return false;
    }

    /// <summary>
    /// 窄扫找到新地址后：把缓存里「挂在 adapter 自身」的 Last/Peak 相对偏移套到新 slot 上。
    /// 子对象上的描述符无法在无 ClrMD 时重定位，留给完整查找。
    /// </summary>
    internal static List<Slot> RemapRelative(List<Slot> slots, IReadOnlyList<Slot> cached)
    {
        int? lastOff = null; byte lastKind = 0;
        int? peakOff = null; byte peakKind = 0;
        foreach (var c in cached)
        {
            if (lastOff == null && c.Last is LiveField lf && lf.Obj == c.Obj)
            {
                lastOff = lf.Offset;
                lastKind = lf.Kind;
            }
            if (peakOff == null && c.Peak is LiveField pf && pf.Obj == c.Obj)
            {
                peakOff = pf.Offset;
                peakKind = pf.Kind;
            }
        }
        if (lastOff == null && peakOff == null)
            return slots;
        var result = new List<Slot>(slots.Count);
        foreach (var s in slots)
        {
            LiveField? last = lastOff is int lo ? new LiveField(s.Obj, s.Mt, lo, lastKind) : null;
            LiveField? peak = peakOff is int po ? new LiveField(s.Obj, s.Mt, po, peakKind) : null;
            result.Add(new Slot(s.Obj, s.Mt, s.MarketOff, s.OrdersOff, s.Feed, last, peak));
        }
        return result;
    }

    internal static void AppendSlot(StringBuilder text, Slot slot)
    {
        text.Append('S').Append('\t').Append(slot.Obj).Append('\t').Append(slot.Mt).Append('\t')
            .Append(slot.MarketOff).Append('\t').Append(slot.OrdersOff).Append('\t')
            .Append(slot.Feed ?? "").Append('\t')
            .Append(FormatField(slot.Last, slot.Obj)).Append('\t')
            .Append(FormatField(slot.Peak, slot.Obj)).Append('\n');
    }

    /// <summary>--selftest：描述符编解码、旧裸数字拒绝、相对重挂。</summary>
    internal static int SelfTest()
    {
        int bad = 0;
        void Check(bool ok, string what)
        {
            if (!ok)
            {
                bad++;
                Console.Error.WriteLine("selftest FAIL slotcache: " + what);
            }
        }

        const ulong obj = 0x1000UL, mt = 0xABCDUL, child = 0x2000UL, childMt = 0xDCBAUL;
        var onAdapter = new LiveField(obj, mt, 40, 1);
        var onChild = new LiveField(child, childMt, 24, 5);

        Check(FormatField(onAdapter, obj) == "@40:1", "format relative");
        Check(FormatField(onChild, obj) == $"{child}:{childMt}:24:5", "format absolute");
        Check(FormatField(null, obj) == "", "format null");

        Check(ParseField("@40:1", obj, mt) == onAdapter, "parse relative");
        Check(ParseField($"{child}:{childMt}:24:5", obj, mt) == onChild, "parse absolute");
        // 旧 v5 冻结数值列：裸数字 / 两段数字绝不能当成偏移
        Check(ParseField("95", obj, mt) == null, "reject bare last");
        Check(ParseField("300", obj, mt) == null, "reject bare peak");
        Check(ParseField("40:1", obj, mt) == null, "reject two-part without @");
        Check(ParseField("@7:1", obj, mt) == null, "reject offset<8");
        Check(ParseField("@40:9", obj, mt) == null, "reject bad kind");
        Check(ParseField("", obj, mt) == null && ParseField(null, obj, mt) == null, "empty null");

        string[] line = { obj.ToString(), mt.ToString(), "16", "24", "dxFeed", "@40:1", $"{child}:{childMt}:24:5" };
        Check(TrySlot(line, out var slot), "tryslot ok");
        Check(slot.Feed == "dxFeed" && slot.Last == onAdapter && slot.Peak == onChild, "tryslot fields");

        // 裸数字末列：槽位仍可读，但 Last/Peak 必须为空（即使误写成 v6 行）
        string[] legacyish = { obj.ToString(), mt.ToString(), "16", "24", "Rithmic", "95", "300" };
        Check(TrySlot(legacyish, out var legacy), "tryslot legacy row");
        Check(legacy.Last == null && legacy.Peak == null, "legacy numerics ignored");

        var cached = new List<Slot>
        {
            new(obj, mt, 16, 24, "", onAdapter, new LiveField(obj, mt, 48, 2)),
        };
        var moved = new List<Slot> { new(0x3000UL, mt, 16, 24, "") };
        var remapped = RemapRelative(moved, cached);
        Check(remapped.Count == 1, "remap count");
        Check(remapped[0].Last == new LiveField(0x3000UL, mt, 40, 1), "remap last");
        Check(remapped[0].Peak == new LiveField(0x3000UL, mt, 48, 2), "remap peak");
        Check(!HasChildLiveField(cached), "relative only => no child");
        Check(HasChildLiveField(new[] { new Slot(obj, mt, 16, 24, "", onChild, null) }), "child detected");

        // 整文件：v5 头必须被拒；v6 往返
        var v5 = new[] { "v5", "1\t2\t3\t4\t5\t6\t7", $"S\t{obj}\t{mt}\t16\t24\tdxFeed\t95\t300" };
        Check(Parse(v5, 1, 2).Slots.Count == 0, "reject v5");
        var sb = new StringBuilder();
        sb.Append(Version).Append('\n')
            .Append("42\t99\t").Append(mt).Append("\t16\t24\t8\t0\n");
        AppendSlot(sb, new Slot(obj, mt, 16, 24, "dxFeed", onAdapter, onChild));
        var round = Parse(sb.ToString().Split('\n'), 42, 99);
        Check(round.Slots.Count == 1, "roundtrip count");
        Check(round.Slots[0].Last == onAdapter && round.Slots[0].Peak == onChild, "roundtrip fields");

        Console.WriteLine(bad == 0 ? "selftest slotcache ok" : $"selftest slotcache failed={bad}");
        return bad;
    }
}
