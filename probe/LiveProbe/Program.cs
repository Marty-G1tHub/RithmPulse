using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;

/// <summary>
/// 只读附着已打开的 OFT.PlatformX，读行情延迟那一个 double。
/// 适配器是小对象，在 Gen0–Gen2。大对象堆里同样的方法表数值是误匹配。
/// 没有静态根。找到后把地址记在临时文件，之后只读进程内存。
/// 代际压缩把对象搬走时，先重读上次命中的那一段。那段里没有，才隔 60 秒整堆再找。
///
/// 1.0：
/// - 每秒写一行 stamp\tmarket\torders\tstate\tseq\tchanged_age_ms[\tfeed\tlast\tpeak]，先写临时文件再改名（G1）。
///   1.0.8 末尾追加连接器名和 last/peak（读不到留空）；旧监视器只看前 6 列。
/// - 多个候选对象时选“最近一次数值有变化”的那个，而不是最大的；一分钟不变标 stale，
///   并跳过这些旧对象重新找一次（S2）。并列时优先带连接器名的 slot。
/// - --parent PID：监视器退出，探针跟着退出（G9）。--pid 指定的进程退出，探针也退出（G15）。
/// - OpenProcess 失败记录错误码并退避，权限不足写 access_denied（G10）。
/// - 所有间隔都用 Environment.TickCount64，不受系统改时间影响（P4）。
///
/// 1.0.3：ATAS 版本对不上（没有 CLR、找不到类型、延迟字段认不出）时写 incompatible，
/// 不再和“暂时没找到对象”的 not_found 混在一起。
/// </summary>
internal static class Program
{
    // 以下文件名和互斥体是与 Python 端、已安装旧版 RithmicWatch 共用的兼容名，不随 RithmPulse 更名。
    const string LiveName = "ATASX-rithmic-live.txt";
    const string CacheName = "ATASX-rithmic-slot.txt";
    const string CacheVersion = "v4";  // 1.0.8：slot 带 feed / last / peak
    const string MutexName = @"Local\RithmicWatchLiveProbe";
    const uint ProcessRights = 0x0010 | 0x0400;
    const uint Synchronize = 0x00100000;
    const long StaleMs = 60_000;
    const long StaleRescanMs = 300_000;
    const long FullScanMs = 60_000;

    static long _seq;
    static nint _parent;

    static int Main(string[] args)
    {
        bool once = args.Any(a => a is "--once" or "-1");
        int? pidArg = null;
        int? parentArg = null;
        for (int i = 0; i < args.Length - 1; i++)
        {
            if (args[i] is "--pid" or "-p" && int.TryParse(args[i + 1], out int p))
                pidArg = p;
            if (args[i] is "--parent" && int.TryParse(args[i + 1], out int q))
                parentArg = q;
        }

        Quiet();
        if (parentArg is int parentPid)
        {
            _parent = OpenProcess(Synchronize, false, parentPid);
            if (_parent == 0)
                return 0; // 监视器已经不在了
        }
        if (!once)
        {
            using var mutex = new Mutex(true, MutexName, out bool created);
            if (!created)
                return 0;
            return RunDaemon(pidArg);
        }

        if (!SampleOnce(pidArg, out var sample))
            return 2;
        WriteLive("ok", sample);
        return 0;
    }

    static bool ParentGone() => _parent != 0 && WaitForSingleObject(_parent, 0) == 0;

    static int RunDaemon(int? pidArg)
    {
        int miss = 0;
        int backoff = 1000;
        int lastError = -1;
        while (!ParentGone())
        {
            int pid = pidArg ?? FirstPid();
            if (pid == 0)
            {
                WriteState("no_atas");
                if (++miss > 20)
                    return 0;
                Thread.Sleep(1000);
                continue;
            }
            miss = 0;
            nint handle = OpenProcess(ProcessRights, false, pid);
            if (handle == 0)
            {
                int err = Marshal.GetLastWin32Error();
                if (err != lastError)
                {
                    ProbeLog.Write($"OpenProcess pid={pid} error={err}");
                    lastError = err;
                }
                if (pidArg != null && err == 87)
                    return 0; // 指定的进程已经不存在
                WriteState(err == 5 ? "access_denied" : "error");
                Thread.Sleep(backoff);
                backoff = Math.Min(backoff * 2, 30_000);
                continue;
            }
            backoff = 1000;
            lastError = -1;
            try
            {
                if (!Watch(pid, handle))
                    return 0;
            }
            catch (Exception ex)
            {
                ProbeLog.Write(ex.GetType().Name + ": " + ex.Message);
                WriteState("error");
                Thread.Sleep(2000);
            }
            finally
            {
                CloseHandle(handle);
            }
            if (pidArg != null)
                return 0;
        }
        return 0;
    }

    /// <summary>盯住一个 ATAS 进程直到它退出。返回 false 表示探针应当退出。</summary>
    static bool Watch(int pid, nint handle)
    {
        long start = StartTicks(handle);
        WriteState("scanning");
        var slots = LoadSlots(pid, start, handle);
        var tracker = new Dictionary<ulong, Seen>();
        var stale = new HashSet<ulong>();
        int failed = 0;
        long nextScan = slots.Count == 0 ? Environment.TickCount64 + FullScanMs : 0;
        long nextStaleRescan = 0;
        while (StillRunning(handle))
        {
            if (ParentGone())
                return false;
            long now = Environment.TickCount64;
            if (!TrySample(handle, slots, tracker, out var sample))
            {
                failed++;
                WriteState(slots.Count == 0 && Finder.Incompatible ? "incompatible" : "not_found");
                if (failed < 3 || now < nextScan)
                {
                    Thread.Sleep(1000);
                    continue;
                }
                nextScan = now + FullScanMs;
                failed = 0;
                WriteState("scanning");
                slots = LoadSlots(pid, start, handle, force: true);
                tracker.Clear();
                continue;
            }
            failed = 0;
            string state = sample.Market <= 0 ? "zero" : sample.ChangedAgeMs > StaleMs ? "stale" : "ok";
            WriteLive(state, sample);
            if (state == "stale" && now >= nextStaleRescan)
            {
                nextStaleRescan = now + StaleRescanMs;
                foreach (var (obj, seen) in tracker)
                    if (now - seen.ChangedAt > StaleMs)
                        stale.Add(obj);
                ProbeLog.Write($"stale {sample.ChangedAgeMs}ms, rescanning without {stale.Count} old objects");
                WriteState("scanning");
                var fresh = Finder.Find(pid, handle, stale);
                if (fresh.Slots.Count > 0)
                {
                    SaveCache(pid, start, fresh);
                    slots = fresh.Slots.Concat(slots.Where(s => !fresh.Slots.Contains(s))).ToList();
                }
            }
            Thread.Sleep(1000);
        }
        return true;
    }

    static bool SampleOnce(int? pidArg, out LiveSample sample)
    {
        sample = LiveSample.None;
        int pid = pidArg ?? FirstPid();
        if (pid == 0)
            return false;
        nint handle = OpenProcess(ProcessRights, false, pid);
        if (handle == 0)
            return false;
        try
        {
            var slots = LoadSlots(pid, StartTicks(handle), handle);
            return TrySample(handle, slots, null, out sample) && sample.Market > 0;
        }
        finally
        {
            CloseHandle(handle);
        }
    }

    static List<Slot> LoadSlots(int pid, long start, nint handle, bool force = false)
    {
        var cached = ReadCache(pid, start);
        if (!force && cached.Slots.Count > 0 && TrySample(handle, cached.Slots, null, out _))
        {
            ProbeLog.Write($"cache slots={cached.Slots.Count}");
            return cached.Slots;
        }
        // 方法表和字段偏移不会变。对象只在原来那一段里挪动，不必再附着诊断会话。
        if (cached.Shape.Mt != 0 && cached.Ranges.Count > 0)
        {
            var narrow = Finder.Scan(handle, cached.Shape, cached.Ranges);
            if (narrow.Slots.Count > 0 && TrySample(handle, narrow.Slots, null, out _))
            {
                ProbeLog.Write($"range slots={narrow.Slots.Count}");
                SaveCache(pid, start, narrow);
                return narrow.Slots;
            }
            ProbeLog.Write("range miss");
        }
        var sw = Stopwatch.StartNew();
        var found = Finder.Find(pid, handle);
        if (found.Slots.Count > 0)
            SaveCache(pid, start, found);
        ProbeLog.Write($"find {sw.ElapsedMilliseconds}ms slots={found.Slots.Count}");
        return found.Slots;
    }

    /// <summary>
    /// 读所有候选，选数值最近变过的那个（并列时取较大的）。
    /// tracker 为 null 时只判断能不能读（用于校验缓存）。
    /// </summary>
    static bool TrySample(nint handle, List<Slot> slots, Dictionary<ulong, Seen>? tracker, out LiveSample sample)
    {
        sample = LiveSample.None;
        if (slots.Count == 0)
            return false;
        long now = Environment.TickCount64;
        bool matched = false;
        double bestMarket = double.NaN;
        double bestOrders = 0;
        long bestChanged = long.MinValue;
        string bestFeed = "";
        int? bestLast = null;
        int? bestPeak = null;
        foreach (var slot in slots)
        {
            if (!ReadSlot(handle, slot, out double market, out double orders))
                continue;
            if (double.IsNaN(market) || market < 0 || market > 3_600_000)
                continue;
            // Adapter 的 market double 仍是主值；只有它是 0 且 ClrMD 读到明确 Median 时才用 Median 充实
            if (market <= 0 && slot.Median is int med && med > 0 && med < 3_600_000)
                market = med;
            long changed = now;
            if (tracker != null)
            {
                if (tracker.TryGetValue(slot.Obj, out var seen))
                    changed = seen.Market == market && seen.Orders == orders ? seen.ChangedAt : now;
                tracker[slot.Obj] = new Seen(market, orders, changed);
            }
            bool better = !matched || changed > bestChanged
                || (changed == bestChanged && Prefer(slot, bestFeed, market, bestMarket));
            if (better)
            {
                bestMarket = market;
                bestOrders = orders;
                bestChanged = changed;
                bestFeed = slot.Feed ?? "";
                bestLast = slot.Last;
                bestPeak = slot.Peak;
            }
            matched = true;
        }
        if (!matched)
            return false;
        int ordersMs = bestOrders > 0 && bestOrders < 3_600_000 ? (int)Math.Round(bestOrders) : 0;
        sample = new LiveSample(
            DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff"),
            (int)Math.Round(bestMarket),
            ordersMs,
            now - bestChanged,
            bestFeed,
            bestLast,
            bestPeak);
        return true;
    }

    /// <summary>变化时刻相同：有名字的优于没名字的；同为有/无名字时取较大的 market。</summary>
    static bool Prefer(Slot slot, string bestFeed, double market, double bestMarket)
    {
        bool named = !string.IsNullOrEmpty(slot.Feed);
        bool bestNamed = !string.IsNullOrEmpty(bestFeed);
        if (named != bestNamed)
            return named;
        return market > bestMarket;
    }

    static bool ReadSlot(nint handle, Slot slot, out double market, out double orders)
    {
        market = 0;
        orders = 0;
        var buf = new byte[8];
        if (!ReadExact(handle, slot.Obj, buf))
            return false;
        if (BitConverter.ToUInt64(buf, 0) != slot.Mt)
            return false;
        if (!ReadExact(handle, slot.Obj + (ulong)slot.MarketOff, buf))
            return false;
        market = BitConverter.ToDouble(buf, 0);
        if (!ReadExact(handle, slot.Obj + (ulong)slot.OrdersOff, buf))
            return false;
        orders = BitConverter.ToDouble(buf, 0);
        return true;
    }

    static void Quiet()
    {
        try
        {
            Process.GetCurrentProcess().PriorityClass = ProcessPriorityClass.BelowNormal;
            Thread.CurrentThread.Priority = ThreadPriority.BelowNormal;
        }
        catch { }
    }

    static ScanResult ReadCache(int pid, long start)
    {
        try
        {
            string path = Path.Combine(Path.GetTempPath(), CacheName);
            if (!File.Exists(path))
                return ScanResult.Empty;
            var lines = File.ReadAllLines(path);
            // 0.5 的 v1/v2 缓存按字段顺序认行情，可能认错，直接丢弃重新扫描。
            if (lines.Length < 2 || lines[0] != CacheVersion)
                return ScanResult.Empty;
            return ParseCache(lines, pid, start);
        }
        catch { return ScanResult.Empty; }
    }

    static ScanResult ParseCache(string[] lines, int pid, long start)
    {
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

    static bool TrySlot(string[] part, out Slot slot)
    {
        slot = default;
        if (part.Length < 4)
            return false;
        if (!ulong.TryParse(part[0], out ulong obj) || !ulong.TryParse(part[1], out ulong mt))
            return false;
        if (!int.TryParse(part[2], out int market) || !int.TryParse(part[3], out int orders))
            return false;
        string feed = part.Length >= 5 ? part[4] : "";
        int? last = part.Length >= 6 && int.TryParse(part[5], out int lv) ? lv : null;
        int? peak = part.Length >= 7 && int.TryParse(part[6], out int pv) ? pv : null;
        slot = new Slot(obj, mt, market, orders, feed, last, peak, null);
        return true;
    }

    static void SaveCache(int pid, long start, ScanResult found)
    {
        var text = new StringBuilder();
        var shape = found.Shape;
        text.Append(CacheVersion).Append('\n')
            .Append(pid).Append('\t').Append(start).Append('\t')
            .Append(shape.Mt).Append('\t').Append(shape.MarketOff).Append('\t')
            .Append(shape.OrdersOff).Append('\t').Append(shape.LevelOff).Append('\t')
            .Append(shape.VisibleOff).Append('\n');
        foreach (var (rangeStart, rangeEnd) in found.Ranges)
            text.Append('R').Append('\t').Append(rangeStart).Append('\t').Append(rangeEnd).Append('\n');
        foreach (var slot in found.Slots)
            text.Append('S').Append('\t').Append(slot.Obj).Append('\t').Append(slot.Mt).Append('\t')
                .Append(slot.MarketOff).Append('\t').Append(slot.OrdersOff).Append('\t')
                .Append(slot.Feed ?? "").Append('\t')
                .Append(slot.Last is int l ? l.ToString() : "").Append('\t')
                .Append(slot.Peak is int pk ? pk.ToString() : "").Append('\n');
        AtomicWrite(Path.Combine(Path.GetTempPath(), CacheName), text.ToString());
    }

    static int FirstPid()
    {
        try
        {
            var list = Process.GetProcessesByName("OFT.PlatformX");
            try { return list.Length == 0 ? 0 : list[0].Id; }
            finally { foreach (var p in list) p.Dispose(); }
        }
        catch { return 0; }
    }

    static bool StillRunning(nint handle)
    {
        return GetExitCodeProcess(handle, out uint code) && code == 259;
    }

    static long StartTicks(nint handle)
    {
        if (!GetProcessTimes(handle, out var created, out _, out _, out _))
            return 0;
        return ((long)created.Hi << 32) | created.Lo;
    }

    static bool ReadExact(nint handle, ulong address, byte[] buf)
    {
        return ReadProcessMemory(handle, unchecked((nint)(long)address), buf, buf.Length, out nint read)
            && read == buf.Length;
    }

    static void WriteLive(string state, LiveSample sample)
    {
        string orders = sample.Orders > 0 ? sample.Orders.ToString() : "";
        // 1.0.8：始终写满 9 列；feed/last/peak 读不到就空。旧监视器只看前 6 列。
        string line = string.Join('\t',
            sample.Stamp,
            sample.Market.ToString(),
            orders,
            state,
            (++_seq).ToString(),
            sample.ChangedAgeMs.ToString(),
            sample.Feed ?? "",
            sample.Last is int last ? last.ToString() : "",
            sample.Peak is int peak ? peak.ToString() : "") + "\n";
        TryAtomicWrite(Path.Combine(Path.GetTempPath(), LiveName), line);
    }

    /// <summary>没有读数时也每秒写一行状态，监视器据此知道探针活着、卡在哪一步。</summary>
    static void WriteState(string state)
    {
        // 状态行也补齐到 9 列
        string line = string.Join('\t', DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff"), "", "", state,
            (++_seq).ToString(), "", "", "", "") + "\n";
        TryAtomicWrite(Path.Combine(Path.GetTempPath(), LiveName), line);
    }

    static void AtomicWrite(string path, string text)
    {
        string tmp = path + ".tmp";
        File.WriteAllText(tmp, text, Encoding.ASCII);
        File.Move(tmp, path, overwrite: true);
    }

    static void TryAtomicWrite(string path, string text)
    {
        // 监视器恰好在读时改名会失败，下一秒再写即可。
        try { AtomicWrite(path, text); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern nint OpenProcess(uint access, bool inherit, int pid);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool CloseHandle(nint handle);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool ReadProcessMemory(nint handle, nint address, byte[] buffer, int size, out nint read);

    [DllImport("kernel32.dll")]
    static extern bool GetProcessTimes(nint handle, out FileTime created, out FileTime exited, out FileTime kernel, out FileTime user);

    [DllImport("kernel32.dll")]
    static extern bool GetExitCodeProcess(nint handle, out uint exitCode);

    [DllImport("kernel32.dll")]
    static extern uint WaitForSingleObject(nint handle, uint milliseconds);

    [StructLayout(LayoutKind.Sequential)]
    struct FileTime
    {
        public uint Lo;
        public uint Hi;
    }

    sealed record LiveSample(string Stamp, int Market, int Orders, long ChangedAgeMs, string Feed = "", int? Last = null, int? Peak = null)
    {
        internal static LiveSample None { get; } = new("", 0, 0, 0);
    }

    readonly record struct Seen(double Market, double Orders, long ChangedAt);
}
