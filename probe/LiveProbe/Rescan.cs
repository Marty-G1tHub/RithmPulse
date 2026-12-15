/// <summary>
/// 1.0.10–1.0.11：何时重新 ClrMD 查找、如何合并 slot、tracker 保龄与退避。纯逻辑，不碰进程内存，--selftest 会跑。
/// 根因：同进程里只要还有一个源能读，旧逻辑就永不重扫；Rithmic 重连换了新
/// ConnectorLatencyAdapter 后仍盯着旧地址，表现为“抓不到最新延迟”。
/// 1.0.11：
/// - 重发现后只裁剪不在新表里的 tracker 地址，保留既有地址的 ChangedAt（避免僵尸对象被洗白成 ok 60 秒）
/// - 连续未发现新地址时按 5s → 15s → 30s → 60s → 120s 指数退避，既不丢重连窗口也不打满 ATAS
/// - incompatible 过启动宽限期（15s）后停止循环扫堆；冷启动宽限期内允许重试
/// </summary>
internal static class Rescan
{
    internal const long StaleMs = 60_000;
    /// <summary>读失败 / 空 slot / 某一路行情源丢失或停滞时的首次重查间隔。</summary>
    internal const long EmptyRetryMs = 5_000;
    /// <summary>两路都还新鲜时的保底重发现（防“旧对象仍在抖、新对象从未入库”）。</summary>
    internal const long PeriodicMs = 120_000;
    /// <summary>某一路行情源数值停住这么久，即使主读数还新鲜也重查（Rithmic 重连换对象）。</summary>
    internal const long SoftStaleMs = 15_000;
    /// <summary>两次完整查找最短间隔，避免 ClrMD 打满 ATAS。</summary>
    internal const long MinGapMs = 3_000;
    /// <summary>ATAS 冷启动可能尚未加载 OFT.Platform.Core.dll，超过此时间仍找不到类型才锁定 incompatible。</summary>
    internal const long IncompatibleGraceMs = 15_000;

    /// <summary>连续重发现未找到新地址时的退避间隔：5s → 15s → 30s → 60s → 120s。</summary>
    internal static long RetryDelayMs(int misses) => misses switch
    {
        <= 0 => EmptyRetryMs,
        1 => 15_000,
        2 => 30_000,
        3 => 60_000,
        _ => PeriodicMs,
    };

    /// <summary>是否已过启动宽限期且确认版本不兼容。</summary>
    internal static bool IsIncompatibleNow(bool slotsEmpty, bool finderIncompatible, long processAgeMs) =>
        slotsEmpty && finderIncompatible && processAgeMs >= IncompatibleGraceMs;

    /// <summary>
    /// 是否该再跑一次 Finder.Find。
    /// incompatible 超过启动宽限期后停止重扫；否则按 misses 退避或 PeriodicMs 保底。
    /// </summary>
    internal static bool NeedDiscover(
        long now, long lastDiscoverAt,
        bool sampleOk, bool bestStale, bool kindGap, bool slotsEmpty,
        bool incompatible = false, long processAgeMs = IncompatibleGraceMs, int misses = 0)
    {
        if (IsIncompatibleNow(slotsEmpty, incompatible, processAgeMs))
            return false;
        long since = now - lastDiscoverAt;
        if (since < MinGapMs)
            return false;
        // 冷启动宽限期内 incompatible 不退避：固定 5s 重试，避免退避把重试推过宽限期提前锁死
        if (slotsEmpty && incompatible && processAgeMs < IncompatibleGraceMs)
            return since >= EmptyRetryMs;
        if (slotsEmpty || !sampleOk || kindGap || bestStale)
            return since >= RetryDelayMs(misses);
        return since >= PeriodicMs;
    }

    /// <summary>
    /// 新鲜查找有结果就整表替换（丢掉重连前的孤儿地址）；临时找不到则保留旧表，避免抖空。
    /// </summary>
    internal static List<Slot> MergeSlots(List<Slot> previous, List<Slot> fresh) =>
        fresh.Count > 0 ? fresh : previous;

    /// <summary>fresh 里是否出现了 previous 没有的新对象地址（用于重置退避计数）。</summary>
    internal static bool HasNewSlot(IReadOnlyList<Slot> previous, IReadOnlyList<Slot> fresh)
    {
        if (fresh.Count == 0)
            return false;
        if (previous.Count == 0)
            return true;
        var prev = new HashSet<ulong>();
        foreach (var s in previous)
            prev.Add(s.Obj);
        foreach (var s in fresh)
            if (!prev.Contains(s.Obj))
                return true;
        return false;
    }

    /// <summary>
    /// 1.0.11：只移出不在当前 slots 里的旧地址，保留存活地址原有的 ChangedAt。
    /// 避免休市或断线时僵尸对象被 tracker.Clear() 洗白回 ChangedAgeMs=0 重新显示 60 秒 ok。
    /// </summary>
    internal static void PruneTracker<T>(Dictionary<ulong, T> tracker, IReadOnlyList<Slot> currentSlots)
    {
        if (tracker.Count == 0)
            return;
        var keep = new HashSet<ulong>();
        foreach (var s in currentSlots)
            keep.Add(s.Obj);
        var drop = new List<ulong>();
        foreach (var obj in tracker.Keys)
            if (!keep.Contains(obj))
                drop.Add(obj);
        foreach (var obj in drop)
            tracker.Remove(obj);
    }

    /// <summary>
    /// 本轮能读到的地址。全部读失败时不动（交给 NeedDiscover）；有部分成功就丢掉读失败的孤儿。
    /// </summary>
    internal static List<Slot> DropUnread(List<Slot> slots, IReadOnlyCollection<ulong> readableObjs)
    {
        if (slots.Count == 0 || readableObjs.Count == 0)
            return slots;
        var kept = new List<Slot>(slots.Count);
        foreach (var s in slots)
            if (Contains(readableObjs, s.Obj))
                kept.Add(s);
        return kept.Count > 0 ? kept : slots;
    }

    static bool Contains(IReadOnlyCollection<ulong> set, ulong obj)
    {
        if (set is HashSet<ulong> hs)
            return hs.Contains(obj);
        foreach (var x in set)
            if (x == obj)
                return true;
        return false;
    }

    /// <summary>上次认出的行情源种类现在完全读不到（对象没了或方法表对不上）。</summary>
    internal static bool KindAbsent(
        IReadOnlyCollection<string> expectedKinds,
        IEnumerable<(string Feed, long AgeMs)> readable)
    {
        if (expectedKinds.Count == 0)
            return false;
        var have = new HashSet<string>(StringComparer.Ordinal);
        foreach (var (feed, _) in readable)
        {
            string kind = FeedName.KindOf(feed);
            if (kind != "")
                have.Add(kind);
        }
        foreach (var kind in expectedKinds)
            if (!have.Contains(kind))
                return true;
        return false;
    }

    /// <summary>
    /// 部分停滞：至少一路还新鲜，另有一路缺席或停住超过 softMs。
    /// 只覆盖“dxFeed 还在跳、Rithmic 旧对象冻住”的重连；全员停住交给 bestStale / Periodic，
    /// 避免休市时每 15 秒打一次 ClrMD。
    /// </summary>
    internal static bool KindStale(
        IReadOnlyCollection<string> expectedKinds,
        IEnumerable<(string Feed, long AgeMs)> readable,
        long softMs = SoftStaleMs)
    {
        if (expectedKinds.Count == 0)
            return false;
        var bestAge = new Dictionary<string, long>(StringComparer.Ordinal);
        foreach (var (feed, age) in readable)
        {
            string kind = FeedName.KindOf(feed);
            if (kind == "")
                continue;
            if (!bestAge.TryGetValue(kind, out long prev) || age < prev)
                bestAge[kind] = age;
        }
        bool anyFresh = false, anyBad = false;
        foreach (var kind in expectedKinds)
        {
            if (!bestAge.TryGetValue(kind, out long age))
            {
                anyBad = true;
                continue;
            }
            if (age <= softMs)
                anyFresh = true;
            else
                anyBad = true;
        }
        return anyFresh && anyBad;
    }

    /// <summary>种类缺口：缺席或软停滞。</summary>
    internal static bool KindGap(
        IReadOnlyCollection<string> expectedKinds,
        IEnumerable<(string Feed, long AgeMs)> readable) =>
        KindAbsent(expectedKinds, readable) || KindStale(expectedKinds, readable);

    internal static HashSet<string> KindsFrom(IEnumerable<Slot> slots)
    {
        var set = new HashSet<string>(StringComparer.Ordinal);
        foreach (var s in slots)
        {
            string k = FeedName.KindOf(s.Feed);
            if (k != "")
                set.Add(k);
        }
        return set;
    }

    /// <summary>--selftest：换 PID / 同进程换连接器 / 读失败再恢复 / 退避 / 保龄 / incompatible 宽限。</summary>
    internal static int SelfTest()
    {
        int bad = 0;
        void Check(bool ok, string what)
        {
            if (!ok)
            {
                bad++;
                Console.Error.WriteLine("selftest FAIL rescan: " + what);
            }
        }

        // 最短间隔：刚查过不立刻再查
        Check(!NeedDiscover(10_000, 9_000, sampleOk: false, bestStale: true, kindGap: true, slotsEmpty: true),
            "min gap blocks");

        // 空 slot / 读失败 → 5s 后重查
        Check(NeedDiscover(10_000, 4_000, sampleOk: false, bestStale: false, kindGap: false, slotsEmpty: true),
            "empty after 5s");
        Check(!NeedDiscover(10_000, 6_000, sampleOk: false, bestStale: false, kindGap: false, slotsEmpty: true),
            "empty before 5s");

        // 1.0.11：退避曲线 5s → 15s → 30s → 60s → 120s
        Check(RetryDelayMs(0) == 5_000 && RetryDelayMs(1) == 15_000 && RetryDelayMs(2) == 30_000
              && RetryDelayMs(3) == 60_000 && RetryDelayMs(4) == 120_000 && RetryDelayMs(9) == 120_000,
            "backoff curve");
        Check(!NeedDiscover(20_000, 10_000, sampleOk: true, bestStale: true, kindGap: false, slotsEmpty: false, misses: 1),
            "miss=1 waits 15s");
        Check(NeedDiscover(25_000, 10_000, sampleOk: true, bestStale: true, kindGap: false, slotsEmpty: false, misses: 1),
            "miss=1 triggers at 15s");

        // 1.0.11：incompatible 过宽限期后停止重扫；宽限期内继续重试
        Check(!NeedDiscover(30_000, 0, sampleOk: false, bestStale: false, kindGap: false, slotsEmpty: true,
                incompatible: true, processAgeMs: IncompatibleGraceMs),
            "incompatible stops after grace");
        Check(NeedDiscover(10_000, 0, sampleOk: false, bestStale: false, kindGap: false, slotsEmpty: true,
                incompatible: true, processAgeMs: 6_000),
            "incompatible retries during startup grace");
        Check(!IsIncompatibleNow(true, true, 5_000) && IsIncompatibleNow(true, true, IncompatibleGraceMs),
            "incompatible grace threshold");
        // 冷启动 5s/10s/15s：宽限期内 misses 退避不生效，固定 5s 重试；满 15s 锁死
        Check(NeedDiscover(5_000, 0, sampleOk: false, bestStale: false, kindGap: false, slotsEmpty: true,
                incompatible: true, processAgeMs: 5_000, misses: 1),
            "cold start retry at 5s despite misses");
        Check(NeedDiscover(10_000, 5_000, sampleOk: false, bestStale: false, kindGap: false, slotsEmpty: true,
                incompatible: true, processAgeMs: 10_000, misses: 2),
            "cold start retry at 10s despite misses");
        Check(!NeedDiscover(9_000, 5_000, sampleOk: false, bestStale: false, kindGap: false, slotsEmpty: true,
                incompatible: true, processAgeMs: 9_000, misses: 1),
            "cold start waits full 5s");
        Check(!NeedDiscover(15_000, 10_000, sampleOk: false, bestStale: false, kindGap: false, slotsEmpty: true,
                incompatible: true, processAgeMs: 15_000, misses: 2),
            "cold start locks at 15s");

        // 同进程：曾有 Rithmic，现在只剩新鲜 dxFeed → kind gap → 重查（模拟 Rithmic 重连换对象）
        var expected = new HashSet<string>(StringComparer.Ordinal) { "dxFeed", "Rithmic" };
        Check(KindAbsent(expected, new[] { ("TheTradingPit dxFeed", 100L) }), "rithmic missing is absent");
        Check(KindGap(expected, new[] { ("TheTradingPit dxFeed", 100L) }), "rithmic missing is gap");
        Check(!KindGap(expected, new[] { ("TheTradingPit dxFeed", 100L), ("Rithmic", 200L) }), "both fresh no gap");
        Check(KindStale(expected, new[] { ("TheTradingPit dxFeed", 100L), ("Rithmic", SoftStaleMs + 1) }),
            "partial soft-stale rithmic");
        Check(!KindStale(expected, new[] { ("TheTradingPit dxFeed", 100L), ("Rithmic", SoftStaleMs - 1) }),
            "rithmic within soft stale");
        Check(!KindStale(expected, new[] { ("TheTradingPit dxFeed", SoftStaleMs + 1), ("Rithmic", SoftStaleMs + 1) }),
            "all soft-stale is not partial");
        Check(KindGap(expected, new[] { ("TheTradingPit dxFeed", 100L), ("Rithmic", SoftStaleMs + 1) }),
            "soft-stale rithmic is gap");
        Check(NeedDiscover(20_000, 10_000, sampleOk: true, bestStale: false, kindGap: true, slotsEmpty: false),
            "kind gap triggers");

        // 主读数 stale → 重查（不再等 5 分钟）
        Check(NeedDiscover(20_000, 10_000, sampleOk: true, bestStale: true, kindGap: false, slotsEmpty: false),
            "best stale triggers");

        // 两路都新鲜：保底 120s
        Check(!NeedDiscover(100_000, 20_000, sampleOk: true, bestStale: false, kindGap: false, slotsEmpty: false),
            "no periodic before 120s");
        Check(NeedDiscover(150_000, 20_000, sampleOk: true, bestStale: false, kindGap: false, slotsEmpty: false),
            "periodic at 120s");

        // 合并：有新结果整表替换（旧地址不得留下冒充）；新结果空则保留旧表
        var oldSlots = new List<Slot> { new(0x100, 1, 240, 224, "Rithmic") };
        var newSlots = new List<Slot> { new(0x200, 1, 240, 224, "Rithmic") };
        var merged = MergeSlots(oldSlots, newSlots);
        Check(merged.Count == 1 && merged[0].Obj == 0x200, "replace drops orphan addr");
        Check(MergeSlots(oldSlots, new List<Slot>()).Count == 1 && MergeSlots(oldSlots, new List<Slot>())[0].Obj == 0x100,
            "empty fresh keeps previous");
        Check(HasNewSlot(oldSlots, newSlots), "detects brand new slot");
        Check(!HasNewSlot(oldSlots, new List<Slot> { new(0x100, 1, 240, 224, "Rithmic") }), "same addr is not new");

        // 1.0.11：PruneTracker 保留存活对象原 ChangedAt，只清已消失地址
        var tr = new Dictionary<ulong, long> { [0x100] = 1000L, [0x999] = 500L };
        PruneTracker(tr, oldSlots);
        Check(tr.Count == 1 && tr[0x100] == 1000L && !tr.ContainsKey(0x999), "prune keeps surviving age");

        // 部分读失败：丢掉读不到的；全失败不动
        var both = new List<Slot>
        {
            new(0x100, 1, 240, 224, "Rithmic"),
            new(0x200, 1, 240, 224, "TheTradingPit dxFeed"),
        };
        var dropped = DropUnread(both, new HashSet<ulong> { 0x200UL });
        Check(dropped.Count == 1 && dropped[0].Obj == 0x200, "drop unread orphan");
        Check(DropUnread(both, new HashSet<ulong>()).Count == 2, "all unread keeps list");

        // 换 PID：新进程没有 expected kinds，不误报 gap；expectedKinds 并集保留重连中的源
        Check(!KindGap(new HashSet<string>(), new[] { ("Rithmic", 50L) }), "new pid no expected");
        var kinds = KindsFrom(both);
        kinds.UnionWith(KindsFrom(dropped));
        Check(kinds.SetEquals(new[] { "dxFeed", "Rithmic" }), "union preserves expected kind across reconnect");

        Console.WriteLine(bad == 0 ? "selftest rescan ok" : $"selftest rescan failed={bad}");
        return bad;
    }
}
