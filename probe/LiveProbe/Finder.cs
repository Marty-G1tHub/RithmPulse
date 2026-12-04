using System.Diagnostics;
using System.Runtime.InteropServices;
using Microsoft.Diagnostics.Runtime;

/// <summary>
/// 找到行情延迟对象。诊断会话只用来拿方法表和字段偏移，随即放开。
/// 随后按大约 60MB/s 读代际堆，读一块让一块，避免把机器打满。
/// 1.0.9 起优先用 ClrMD 列出的全部 adapter 地址；列不出时才按方法表扫堆（读到正数或两个对象就停）。命中的段一并返回。
/// 1.0.11：Last / Peak 改为记录 LiveField（对象地址 + 方法表 + 字段偏移 + 类型），由每秒 ReadSlot 实时重读；
/// 去掉扫描期静态 Median 回填，避免行情断开归零后拿旧值顶替。
/// </summary>
internal static class Finder
{
    const int Chunk = 1024 * 1024;
    const int MsPerMb = 15;

    const int Page = 4096;

    /// <summary>
    /// 1.0.3：上一次 Find 是不是因为 ATAS 版本对不上而失败（进程里没有 CLR、找不到
    /// ConnectorLatencyAdapter、延迟字段认不出）。这时扫多少遍都没用，探针写 incompatible。
    /// </summary>
    internal static bool Incompatible { get; private set; }

    internal static ScanResult Find(int pid, nint handle, IReadOnlySet<ulong>? exclude = null)
    {
        if (!TryPrepare(pid, out var shape, out var ranges, out var adapters, out var feeds, out var extras))
            return ScanResult.Empty;
        // 1.0.9：ClrMD 已经列出全部 adapter，直接逐个校验，不再扫到第一个正数就停，免得漏掉第二个行情源。
        var direct = FromAdapters(handle, shape, ranges, adapters, exclude, feeds, extras);
        if (direct.Slots.Count > 0)
            return direct;
        return Scan(handle, shape, ranges, exclude, feeds, extras);
    }

    static ScanResult FromAdapters(
        nint handle, Shape shape, List<(ulong Start, ulong End)> ranges, List<ulong> adapters,
        IReadOnlySet<ulong>? exclude, IReadOnlyDictionary<ulong, string> feeds, IReadOnlyDictionary<ulong, Extras> extras)
    {
        var slots = new List<Slot>();
        var hitRanges = new List<(ulong Start, ulong End)>();
        foreach (ulong obj in adapters)
        {
            if (exclude != null && exclude.Contains(obj))
                continue;
            // 诊断会话没挂起进程，地址可能已被 GC 搬走：方法表对得上才收
            if (!ReadU64(handle, obj, out ulong mt) || mt != shape.Mt)
                continue;
            if (!Accept(handle, obj, shape, out _))
                continue;
            feeds.TryGetValue(obj, out var feed);
            extras.TryGetValue(obj, out var extra);
            slots.Add(new Slot(obj, shape.Mt, shape.MarketOff, shape.OrdersOff, feed ?? "", extra.Last, extra.Peak));
            foreach (var r in ranges)
                if (obj >= r.Start && obj < r.End && !hitRanges.Contains(r))
                    hitRanges.Add(r);
        }
        Log($"direct slots={slots.Count} of adapters={adapters.Count}");
        return new ScanResult(slots, shape, hitRanges);
    }

    static bool TryPrepare(
        int pid, out Shape shape, out List<(ulong Start, ulong End)> ranges, out List<ulong> adapters,
        out Dictionary<ulong, string> feeds, out Dictionary<ulong, Extras> extras)
    {
        shape = default;
        ranges = new List<(ulong, ulong)>();
        adapters = new List<ulong>();
        feeds = new Dictionary<ulong, string>();
        extras = new Dictionary<ulong, Extras>();
        DataTarget? target = null;
        ClrRuntime? runtime = null;
        var sw = Stopwatch.StartNew();
        Incompatible = false;
        try
        {
            target = DataTarget.AttachToProcess(pid, suspend: false);
            if (target.ClrVersions.IsEmpty)
            {
                Log("no CLR in target process");
                Incompatible = true;
                return false;
            }
            runtime = target.ClrVersions[0].CreateRuntime();
            runtime.FlushCachedData();
            if (!TryShape(runtime, out shape))
            {
                Log("mt missing");
                Incompatible = true;
                return false;
            }
            foreach (var seg in runtime.Heap.Segments)
            {
                if (seg.Kind is not (GCSegmentKind.Generation0 or GCSegmentKind.Generation1 or GCSegmentKind.Generation2))
                    continue;
                ulong start = seg.ObjectRange.Start;
                ulong end = seg.ObjectRange.End;
                if (end > start)
                    ranges.Add((start, end));
            }
            DiscoverFeeds(runtime, shape.Mt, adapters, feeds, extras);
            Log($"layout {sw.ElapsedMilliseconds}ms ranges={ranges.Count} marketOff={shape.MarketOff} ordersOff={shape.OrdersOff} feeds={feeds.Count} extras={extras.Count}");
            return ranges.Count > 0;
        }
        finally
        {
            runtime?.Dispose();
            target?.Dispose();
        }
    }

    /// <summary>
    /// 1.0.9–1.0.11：用 ClrMD 枚举全部 ConnectorLatencyAdapter，记下地址、白名单连接器名，
    /// 以及可用于每秒实时读取的 Last / Peak 字段描述符（LiveField）。
    /// </summary>
    static void DiscoverFeeds(
        ClrRuntime runtime, ulong mt, List<ulong> adapters,
        Dictionary<ulong, string> feeds, Dictionary<ulong, Extras> extras)
    {
        ClrHeap? heap;
        try { heap = runtime.Heap; }
        catch { return; }
        if (heap == null || !heap.CanWalkHeap)
            return;
        try
        {
            foreach (ClrObject obj in heap.EnumerateObjects())
            {
                if (!obj.IsValid || obj.Type == null || obj.Type.MethodTable != mt)
                    continue;
                adapters.Add(obj.Address);
                var (name, via) = NameFrom(obj);
                if (!string.IsNullOrEmpty(name))
                    feeds[obj.Address] = Sanitize(name!);
                var extra = ExtrasFrom(obj);
                if (extra.Last.HasValue || extra.Peak.HasValue)
                    extras[obj.Address] = extra;
                Log($"adapter 0x{obj.Address:x} feed={(string.IsNullOrEmpty(name) ? "unnamed" : Sanitize(name!))} via={via}"
                    + $" last={(extra.Last.HasValue ? "live" : "-")} peak={(extra.Peak.HasValue ? "live" : "-")}");
            }
        }
        catch (Exception ex)
        {
            Log("feed discover: " + ex.GetType().Name + ": " + ex.Message);
        }
        Log($"feed walk adapters={adapters.Count} named={feeds.Count}");
    }

    const int NameDepth = 3;
    const int NameNodes = 300;

    /// <summary>
    /// 从 adapter 出发广度优先（最多 3 跳、300 个对象），优先走类型名像 Connector / DxFeed / Rithmic 的引用。
    /// 任何字段里的字符串只要过白名单就收，最浅的优先。类型名旁证与字符串冲突时信类型名。
    /// </summary>
    static (string? Name, string Via) NameFrom(ClrObject adapter)
    {
        if (adapter.Type == null)
            return (null, "no-type");
        var queue = new Queue<(ClrObject Obj, int Depth, string Path)>();
        var visited = new HashSet<ulong> { adapter.Address };
        queue.Enqueue((adapter, 0, "adapter"));
        string hint = "", hintPath = "";
        string? found = null;
        string foundPath = "";
        int nodes = 0;
        while (queue.Count > 0 && nodes < NameNodes)
        {
            var (o, depth, path) = queue.Dequeue();
            nodes++;
            if (o.Type == null)
                continue;
            if (depth > 0 && hint == "")
            {
                string k = FeedName.KindOfType(o.Type.Name);
                if (k != "")
                {
                    hint = k;
                    hintPath = path + ":" + o.Type.Name;
                }
            }
            var next = new List<(ClrObject, string, bool)>();
            foreach (ClrInstanceField field in o.Type.Fields)
            {
                if (!field.IsObjectReference)
                    continue;
                string fname = field.Name ?? "";
                ClrObject child;
                try { child = o.ReadObjectField(fname); }
                catch { continue; }
                if (child.IsNull || !child.IsValid || child.Type == null)
                    continue;
                if (child.Type.IsString)
                {
                    if (found != null)
                        continue;
                    string? s;
                    try { s = child.AsString(256); }
                    catch { continue; }
                    if (FeedName.LooksLikeFeed(s))
                    {
                        found = s!.Trim();
                        foundPath = path + "." + fname;
                    }
                    continue;
                }
                if (depth >= NameDepth || !visited.Add(child.Address))
                    continue;
                string tn = child.Type.Name ?? "";
                bool likely = tn.Contains("Connector", StringComparison.OrdinalIgnoreCase)
                    || FeedName.KindOfType(tn) != ""
                    || fname.Contains("connector", StringComparison.OrdinalIgnoreCase);
                next.Add((child, path + "." + fname, likely));
            }
            // 连接器方向的引用先排队
            foreach (var (c, p, likely) in next.Where(n => n.Item3).Concat(next.Where(n => !n.Item3)))
                queue.Enqueue((c, depth + 1, p));
            if (found != null && hint != "")
                break;
            if (found != null && depth >= 1)
                break;
        }
        if (found != null)
        {
            string kind = FeedName.KindOf(found);
            if (hint != "" && kind != "" && kind != hint)
                return (hint, $"type {hintPath} (string '{Sanitize(found)}' at {foundPath} disagreed)");
            return (found, "string " + foundPath);
        }
        if (hint != "")
            return (hint, "type " + hintPath);
        return (null, $"none nodes={nodes}");
    }

    static string Sanitize(string s) =>
        s.Replace('\t', ' ').Replace('\r', ' ').Replace('\n', ' ').Trim();

    /// <summary>
    /// 1.0.11：在 Adapter 及其一跳引用上定位 last / peak 的实时可读内存字段（LiveField）。
    /// 不再保存扫描瞬间的静态数值，每秒由 ReadSlot 校验方法表后实时重读。
    /// </summary>
    static Extras ExtrasFrom(ClrObject obj)
    {
        LiveField? last = null, peak = null;
        CollectLiveFields(obj, ref last, ref peak, depth: 0);
        return new Extras(last, peak);
    }

    static void CollectLiveFields(ClrObject obj, ref LiveField? last, ref LiveField? peak, int depth)
    {
        if (!obj.IsValid || obj.Type == null || obj.Type.MethodTable == 0 || depth > 1)
            return;
        ulong mt = obj.Type.MethodTable;
        foreach (ClrInstanceField field in obj.Type.Fields)
        {
            string fname = field.Name ?? "";
            try
            {
                string kind = FeedName.ExtraKind(fname);
                if (kind is "last" or "peak" && field.Offset >= 0 && IsNumericElement(field.ElementType))
                {
                    int? ms = ReadNumericMs(obj, fname, field.ElementType);
                    if (ms is >= 0 and <= 3_600_000)
                        AssignField(kind, new LiveField(obj.Address, mt, field.Offset + 8, ElementKind(field.ElementType)),
                            ref last, ref peak);
                }
                else if (kind is "last" or "peak" && field.Offset >= 0 && field.Type?.Name == "System.TimeSpan")
                {
                    int ticksOff = FindTicksOffset(field.Type);
                    if (ticksOff >= 0)
                    {
                        long ticks = obj.ReadValueTypeField(fname).ReadField<long>("_ticks");
                        double ms = TimeSpan.FromTicks(ticks).TotalMilliseconds;
                        if (ms >= 0 && ms < 3_600_000)
                            AssignField(kind, new LiveField(obj.Address, mt, field.Offset + ticksOff + 8, 5),
                                ref last, ref peak);
                    }
                }
                else if (field.IsObjectReference && depth < 1)
                {
                    ClrObject child = obj.ReadObjectField(fname);
                    if (child.IsValid && !child.IsNull && child.Type is { IsString: false })
                        CollectLiveFields(child, ref last, ref peak, depth + 1);
                }
            }
            catch { }
        }
    }

    static int FindTicksOffset(ClrType tsType)
    {
        foreach (var sub in tsType.Fields)
            if (sub.Name == "_ticks" && sub.Offset >= 0)
                return sub.Offset;
        return -1;
    }

    static void AssignField(string kind, LiveField desc, ref LiveField? last, ref LiveField? peak)
    {
        if (kind == "last" && last == null)
            last = desc;
        else if (kind == "peak" && peak == null)
            peak = desc;
    }

    static bool IsNumericElement(ClrElementType et) =>
        et is ClrElementType.Double or ClrElementType.Float or ClrElementType.Int32 or ClrElementType.Int64;

    static byte ElementKind(ClrElementType et) => et switch
    {
        ClrElementType.Double => 1,
        ClrElementType.Float => 2,
        ClrElementType.Int32 => 3,
        ClrElementType.Int64 => 4,
        _ => 0,
    };

    static int? ReadNumericMs(ClrObject obj, string fname, ClrElementType et)
    {
        try
        {
            if (et == ClrElementType.Double)
            {
                double v = obj.ReadField<double>(fname);
                if (double.IsNaN(v) || double.IsInfinity(v))
                    return null;
                return (int)Math.Round(v);
            }
            if (et == ClrElementType.Float)
            {
                float v = obj.ReadField<float>(fname);
                if (float.IsNaN(v) || float.IsInfinity(v))
                    return null;
                return (int)Math.Round(v);
            }
            if (et == ClrElementType.Int32)
                return obj.ReadField<int>(fname);
            if (et == ClrElementType.Int64)
            {
                long v = obj.ReadField<long>(fname);
                if (v > 3_600_000L)
                    return (int)Math.Round(TimeSpan.FromTicks(v).TotalMilliseconds);
                return (int)v;
            }
        }
        catch { }
        return null;
    }

    static bool TryShape(ClrRuntime runtime, out Shape shape)
    {
        shape = default;
        foreach (var mod in runtime.EnumerateModules())
        {
            if ((mod.Name ?? "").IndexOf("OFT.Platform.Core", StringComparison.OrdinalIgnoreCase) < 0)
                continue;
            ClrType? type;
            try { type = mod.GetTypeByName("OFT.Platform.Managers.Connections.ConnectorLatencyAdapter"); }
            catch { return false; }
            if (type == null)
                return false;
            var doubles = new List<FieldOff>(2);
            foreach (var field in type.Fields)
            {
                string name = field.Type?.Name ?? "";
                if (!name.Contains("LatencyValue", StringComparison.Ordinal) || !name.Contains("Double", StringComparison.Ordinal))
                    continue;
                if (field.Type == null)
                    continue;
                int value = -1, level = -1, visible = -1;
                // Offset 从第一个字段算起。对象指针指着前面 8 字节的方法表。进程是 x64。
                foreach (var sub in field.Type.Fields)
                {
                    int at = field.Offset + sub.Offset + 8;
                    // 只认 8 字节 double。按 double 读 4 字节 float 会读出垃圾（1.0 修复 G13）。
                    if (sub.ElementType == ClrElementType.Double && value < 0)
                        value = at;
                    else if (sub.ElementType == ClrElementType.Int32 && level < 0)
                        level = at;
                    else if (sub.ElementType == ClrElementType.Boolean && visible < 0)
                        visible = at;
                }
                if (value > 8 && level > 0 && visible > 0)
                    doubles.Add(new FieldOff(field.Name ?? "", value, level, visible));
            }
            if (!TryPick(doubles, out var market, out var orders))
                return false;
            shape = new Shape(type.MethodTable, market.Value, orders.Value, market.Level, market.Visible);
            return true;
        }
        return false;
    }

    /// <summary>
    /// 按字段名认行情和订单（1.0 修复 G13）。名字认不出且恰好两个时，沿用 0.5 的
    /// “第二个是行情”并写日志；超过两个又认不出就放弃，不去猜。
    /// </summary>
    internal static bool TryPick(List<FieldOff> fields, out FieldOff market, out FieldOff orders)
    {
        market = default;
        orders = default;
        var m = fields.Where(f => f.Name.Contains("market", StringComparison.OrdinalIgnoreCase)).ToList();
        var o = fields.Where(f => f.Name.Contains("order", StringComparison.OrdinalIgnoreCase)).ToList();
        if (m.Count == 1 && o.Count == 1 && m[0] != o[0])
        {
            market = m[0];
            orders = o[0];
            return true;
        }
        if (fields.Count == 2)
        {
            Log($"field names not recognised ({fields[0].Name}, {fields[1].Name}); using declaration order");
            market = fields[1];
            orders = fields[0];
            return true;
        }
        Log($"latency fields ambiguous count={fields.Count}");
        return false;
    }

    internal static ScanResult Scan(
        nint handle, Shape shape, List<(ulong Start, ulong End)> ranges, IReadOnlySet<ulong>? exclude = null,
        IReadOnlyDictionary<ulong, string>? feeds = null, IReadOnlyDictionary<ulong, Extras>? extras = null)
    {
        var buf = new byte[Chunk];
        var slots = new List<Slot>();
        var hitRanges = new List<(ulong Start, ulong End)>();
        long bytes = 0;
        var sw = Stopwatch.StartNew();
        foreach (var (start, end) in ranges)
        {
            ulong addr = start;
            if ((addr & 7) != 0)
                addr = (addr + 7) & ~7UL;
            while (addr + 8 <= end)
            {
                int want = (int)Math.Min((ulong)buf.Length, end - addr) & ~7;
                if (want < 8)
                    break;
                int got = ReadChunk(handle, addr, buf, want);
                if (got < 8)
                {
                    // 读不了的地方按页跳过，不再一次跳 64KB 把后面的对象跳掉（1.0 修复 P7）。
                    addr = (addr & ~(ulong)(Page - 1)) + Page;
                    Pace(sw, bytes);
                    continue;
                }
                bytes += got;
                var data = MemoryMarshal.Cast<byte, ulong>(buf.AsSpan(0, got));
                int from = 0;
                while (from < data.Length)
                {
                    int rel = data[from..].IndexOf(shape.Mt);
                    if (rel < 0)
                        break;
                    ulong obj = addr + (ulong)(from + rel) * 8;
                    if (exclude != null && exclude.Contains(obj))
                    {
                        from += rel + 1;
                        continue;
                    }
                    if (Accept(handle, obj, shape, out double market))
                    {
                        string feed = "";
                        if (feeds != null && feeds.TryGetValue(obj, out var found) && found != null)
                            feed = found;
                        Extras extra = default;
                        extras?.TryGetValue(obj, out extra);
                        slots.Add(new Slot(obj, shape.Mt, shape.MarketOff, shape.OrdersOff, feed, extra.Last, extra.Peak));
                        if (!hitRanges.Contains((start, end)))
                            hitRanges.Add((start, end));
                        bool live = market > 0 && market < 3_600_000;
                        if (live || slots.Count >= 2)
                        {
                            Log($"scan stop bytes={bytes} ms={sw.ElapsedMilliseconds} slots={slots.Count} market={(int)Math.Round(market)}");
                            return new ScanResult(slots, shape, hitRanges);
                        }
                    }
                    from += rel + 1;
                }
                addr += (ulong)got;
                Pace(sw, bytes);
            }
        }
        Log($"scan done bytes={bytes} ms={sw.ElapsedMilliseconds} slots={slots.Count}");
        return new ScanResult(slots, shape, hitRanges);
    }

    static bool Accept(nint handle, ulong obj, Shape shape, out double market)
    {
        market = 0;
        if (!ReadI32(handle, obj + (ulong)shape.LevelOff, out int level) || level is < 0 or > 15)
            return false;
        if (!ReadByte(handle, obj + (ulong)shape.VisibleOff, out byte visible) || visible > 1)
            return false;
        if (!ReadF64(handle, obj + (ulong)shape.MarketOff, out market) || double.IsNaN(market) || market is < 0 or > 3_600_000)
            return false;
        return true;
    }

    // 每读 1MB 至少花 15ms，大约 60MB/s。剩下的时间让给 ATAS。
    static void Pace(Stopwatch sw, long bytes)
    {
        long want = (bytes / Chunk) * MsPerMb;
        long ahead = want - sw.ElapsedMilliseconds;
        if (ahead > 1)
            Thread.Sleep((int)Math.Min(ahead, 40));
    }

    static int ReadChunk(nint handle, ulong addr, byte[] buf, int want)
    {
        if (!ReadProcessMemory(handle, unchecked((nint)(long)addr), buf, want, out nint read))
            read = read < 0 ? 0 : read;
        int got = (int)read;
        if (got > want)
            got = want;
        return got & ~7;
    }

    static bool ReadI32(nint handle, ulong addr, out int value)
    {
        var buf = new byte[4];
        value = 0;
        if (!ReadFull(handle, addr, buf))
            return false;
        value = BitConverter.ToInt32(buf, 0);
        return true;
    }

    static bool ReadU64(nint handle, ulong addr, out ulong value)
    {
        var buf = new byte[8];
        value = 0;
        if (!ReadFull(handle, addr, buf))
            return false;
        value = BitConverter.ToUInt64(buf, 0);
        return true;
    }

    static bool ReadByte(nint handle, ulong addr, out byte value)
    {
        var buf = new byte[1];
        value = 0;
        if (!ReadFull(handle, addr, buf))
            return false;
        value = buf[0];
        return true;
    }

    static bool ReadF64(nint handle, ulong addr, out double value)
    {
        var buf = new byte[8];
        value = 0;
        if (!ReadFull(handle, addr, buf))
            return false;
        value = BitConverter.ToDouble(buf, 0);
        return true;
    }

    static bool ReadFull(nint handle, ulong addr, byte[] buf)
    {
        return ReadProcessMemory(handle, unchecked((nint)(long)addr), buf, buf.Length, out nint read)
            && read == buf.Length;
    }

    static void Log(string text) => ProbeLog.Write(text);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool ReadProcessMemory(nint handle, nint address, byte[] buffer, int size, out nint read);

    internal readonly record struct FieldOff(string Name, int Value, int Level, int Visible);
}

internal readonly record struct Shape(ulong Mt, int MarketOff, int OrdersOff, int LevelOff, int VisibleOff);

/// <summary>1.0.11：可用于 1Hz ReadProcessMemory 实时重读的字段描述符（读前校验对象方法表）。</summary>
internal readonly record struct LiveField(ulong Obj, ulong Mt, int Offset, byte Kind);

internal readonly record struct Extras(LiveField? Last, LiveField? Peak);

internal readonly record struct ScanResult(List<Slot> Slots, Shape Shape, List<(ulong Start, ulong End)> Ranges)
{
    internal static ScanResult Empty { get; } = new(new List<Slot>(), default, new List<(ulong, ulong)>());
}

/// <summary>1.0.11：Feed 只收白名单名字；Last / Peak 为实时读取的 LiveField（不缓存冻结快照）。</summary>
internal readonly record struct Slot(
    ulong Obj, ulong Mt, int MarketOff, int OrdersOff,
    string Feed = "", LiveField? Last = null, LiveField? Peak = null);
