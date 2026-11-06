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
/// - 1.0.9：每个仍在更新的行情源各写一行，主读数在最后一行（旧监视器只读最后一行）。
/// - 多个候选对象时主读数选“最近一次数值有变化”的那个，而不是最大的；一分钟不变标 stale，
///   并跳过这些旧对象重新找一次（S2）。并列时优先带连接器名的 slot。
/// - --parent PID：监视器退出，探针跟着退出（G9）。--pid 指定的进程退出，探针也退出（G15）。
/// - OpenProcess 失败记录错误码并退避，权限不足写 access_denied（G10）。
/// - 所有间隔都用 Environment.TickCount64，不受系统改时间影响（P4）。
///
/// 1.0.3：ATAS 版本对不上（没有 CLR、找不到类型、延迟字段认不出）时写 incompatible，
/// 不再和“暂时没找到对象”的 not_found 混在一起。
///
/// 1.0.10：ATAS 退出重开 / 连接器断线重连后重新发现：
/// - 同一 ATAS 进程里只要有一路还能读，旧逻辑从不整表重扫，Rithmic 换了新 adapter 就盯死旧地址。
///   现在按行情源种类缺口、主读数 stale、读失败、保底周期触发 ClrMD 重找，有结果就整表替换。
/// - 完整查找可能要数秒：期间每秒写 scanning 心跳，避免监视器把探针当成死了。
/// - ATAS 暂时退出时探针继续等（仍受 --parent 约束），不再 20 秒无进程就自杀。
/// </summary>
internal static class Program
{
    // 以下文件名和互斥体是与 Python 端、已安装旧版 RithmicWatch 共用的兼容名，不随 RithmPulse 更名。
    const string LiveName = "ATASX-rithmic-live.txt";
    const string CacheName = "ATASX-rithmic-slot.txt";
    const string CacheVersion = "v5";  // 1.0.9：名字改走白名单；1.0.10 缓存格式不变
    const string MutexName = @"Local\RithmicWatchLiveProbe";
    const uint ProcessRights = 0x0010 | 0x0400;
    const uint Synchronize = 0x00100000;
    static long StaleMs => Rescan.StaleMs;

    static long _seq;
    static nint _parent;
    static readonly object LiveGate = new();

    static int Main(string[] args)
    {
        if (args.Any(a => a == "--selftest"))
            return FeedName.SelfTest();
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

        if (!SampleOnce(pidArg, out var sample, out var all))
            return 2;
        WriteLive("ok", sample, all);
        return 0;
    }

    static bool ParentGone() => _parent != 0 && WaitForSingleObject(_parent, 0) == 0;

    static int RunDaemon(int? pidArg)
    {
        int backoff = 1000;
        int lastError = -1;
        while (!ParentGone())
        {
            int pid = pidArg ?? FirstPid();
            if (pid == 0)
            {
                // 1.0.10：ATAS 退出后继续等重开（由 --parent 收束），不再 20 秒无进程就退出。
                WriteState("no_atas");
                Thread.Sleep(1000);
                continue;
            }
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
        var expectedKinds = Rescan.KindsFrom(slots);
        long lastDiscover = Environment.TickCount64;
        int failed = 0;
        while (StillRunning(handle))
        {
            if (ParentGone())
                return false;
            long now = Environment.TickCount64;
            if (!TrySample(handle, slots, tracker, out var sample, out var all))
            {
                failed++;
                WriteState(slots.Count == 0 && Finder.Incompatible ? "incompatible" : "not_found");
                if (Rescan.NeedDiscover(now, lastDiscover, sampleOk: false, bestStale: false,
                        kindGap: false, slotsEmpty: slots.Count == 0) || failed >= 3)
                {
                    Rediscover(pid, start, handle, ref slots, tracker, ref expectedKinds, ref lastDiscover, force: true);
                    failed = 0;
                }
                Thread.Sleep(1000);
                continue;
            }
            failed = 0;
            // 丢掉本轮读失败的孤儿地址（方法表对不上 / 读不了），避免继续当活源
            var readable = new HashSet<ulong>();
            foreach (var row in all)
                if (row.Obj != 0)
                    readable.Add(row.Obj);
            int before = slots.Count;
            slots = Rescan.DropUnread(slots, readable);
            if (slots.Count != before)
                ProbeLog.Write($"drop unread slots {before}->{slots.Count}");

            bool bestStale = sample.ChangedAgeMs > StaleMs;
            bool kindGap = Rescan.KindGap(expectedKinds,
                all.Select(a => (a.Feed, a.ChangedAgeMs)));
            string state = sample.Market <= 0 ? "zero" : bestStale ? "stale" : "ok";
            WriteLive(state, sample, all);

            if (Rescan.NeedDiscover(now, lastDiscover, sampleOk: true, bestStale, kindGap, slotsEmpty: false))
            {
                string why = kindGap ? "kind_gap" : bestStale ? "stale" : "periodic";
                ProbeLog.Write($"rediscover why={why} age={sample.ChangedAgeMs}ms kinds={string.Join(",", expectedKinds)}");
                WriteState("scanning");
                Rediscover(pid, start, handle, ref slots, tracker, ref expectedKinds, ref lastDiscover, force: true);
            }
            Thread.Sleep(1000);
        }
        return true;
    }

    static void Rediscover(
        int pid, long start, nint handle,
        ref List<Slot> slots, Dictionary<ulong, Seen> tracker,
        ref HashSet<string> expectedKinds, ref long lastDiscover, bool force)
    {
        _ = force;
        using (LiveBeat.Scanning())
        {
            var fresh = Finder.Find(pid, handle);
            lastDiscover = Environment.TickCount64;
            var merged = Rescan.MergeSlots(slots, fresh.Slots);
            if (fresh.Slots.Count > 0)
            {
                SaveCache(pid, start, fresh);
                // 整表重找后清空年龄：否则旧地址的 ChangedAt 会让软停滞立刻再次触发重查
                tracker.Clear();
                slots = merged;
                expectedKinds = Rescan.KindsFrom(slots);
                ProbeLog.Write($"rediscover slots={slots.Count} kinds={string.Join(",", expectedKinds)}");
            }
            else
                ProbeLog.Write("rediscover miss, keeping previous slots");
        }
    }

    static bool SampleOnce(int? pidArg, out LiveSample sample, out List<LiveSample> all)
    {
        sample = LiveSample.None;
        all = new List<LiveSample>();
        int pid = pidArg ?? FirstPid();
        if (pid == 0)
            return false;
        nint handle = OpenProcess(ProcessRights, false, pid);
        if (handle == 0)
            return false;
        try
        {
            var slots = LoadSlots(pid, StartTicks(handle), handle);
            return TrySample(handle, slots, null, out sample, out all) && sample.Market > 0;
        }
        finally
        {
            CloseHandle(handle);
        }
    }

    static List<Slot> LoadSlots(int pid, long start, nint handle, bool force = false)
    {
        var cached = ReadCache(pid, start);
        if (!force && cached.Slots.Count > 0 && TrySample(handle, cached.Slots, null, out _, out _))
        {
            ProbeLog.Write($"cache slots={cached.Slots.Count}");
            return cached.Slots;
        }
        // 方法表和字段偏移不会变。对象只在原来那一段里挪动，不必再附着诊断会话。
        // 1.0.9：上次认出过连接器名时不走窄扫（窄扫拿不到名字，也可能只找到一个源），直接完整查找。
        bool hadNames = cached.Slots.Any(x => !string.IsNullOrEmpty(x.Feed));
        if (!force && !hadNames && cached.Shape.Mt != 0 && cached.Ranges.Count > 0)
        {
            var narrow = Finder.Scan(handle, cached.Shape, cached.Ranges);
            if (narrow.Slots.Count > 0 && TrySample(handle, narrow.Slots, null, out _, out _))
            {
                ProbeLog.Write($"range slots={narrow.Slots.Count}");
                SaveCache(pid, start, narrow);
                return narrow.Slots;
            }
            ProbeLog.Write("range miss");
        }
        var sw = Stopwatch.StartNew();
        ScanResult found;
        using (LiveBeat.Scanning())
            found = Finder.Find(pid, handle);
        if (found.Slots.Count > 0)
            SaveCache(pid, start, found);
        ProbeLog.Write($"find {sw.ElapsedMilliseconds}ms slots={found.Slots.Count}");
        return found.Slots;
    }

    /// <summary>
    /// 读所有候选。主读数是数值最近变过的那个；并列时有名字的优先，其次 dxFeed，再其次较大的。
    /// 1.0.9：all 里是每个能读的 slot 各自的读数（多行情源一起显示）。
    /// tracker 为 null 时只判断能不能读（用于校验缓存）。
    /// </summary>
    static bool TrySample(nint handle, List<Slot> slots, Dictionary<ulong, Seen>? tracker,
        out LiveSample sample, out List<LiveSample> all)
    {
        sample = LiveSample.None;
        all = new List<LiveSample>();
        if (slots.Count == 0)
            return false;
        long now = Environment.TickCount64;
        string stamp = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff");
        LiveSample? best = null;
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
            bool moved = false;
            if (tracker != null)
            {
                if (tracker.TryGetValue(slot.Obj, out var seen))
                {
                    bool same = seen.Market == market && seen.Orders == orders;
                    changed = same ? seen.ChangedAt : now;
                    moved = seen.Moved || !same;
                }
                tracker[slot.Obj] = new Seen(market, orders, changed, moved);
            }
            int m = (int)Math.Round(market);
            int ordersMs = orders > 0 && orders < 3_600_000 ? (int)Math.Round(orders) : 0;
            string feed = FeedName.LooksLikeFeed(slot.Feed) ? slot.Feed : "";
            var cur = new LiveSample(stamp, m, ordersMs, now - changed, feed,
                FeedName.PlausibleLast(slot.Last, m), FeedName.PlausiblePeak(slot.Peak, m), moved, slot.Obj);
            all.Add(cur);
            if (best == null || Better(cur, best))
                best = cur;
        }
        if (best == null)
            return false;
        sample = best;
        return true;
    }

    /// <summary>
    /// 一分钟内变过的优先于更久没变的。都还新鲜时主源要稳定：有名字 &gt; 没名字，dxFeed &gt; 其他，
    /// 再比谁最近变过、谁较大；都不新鲜时谁最近变过就选谁。
    /// </summary>
    static bool Better(LiveSample cur, LiveSample best)
    {
        bool cf = cur.ChangedAgeMs <= StaleMs, bf = best.ChangedAgeMs <= StaleMs;
        if (cf != bf)
            return cf;
        bool named = cur.Feed != "", bestNamed = best.Feed != "";
        bool dx = FeedName.KindOf(cur.Feed) == "dxFeed", bestDx = FeedName.KindOf(best.Feed) == "dxFeed";
        if (cf)
        {
            if (named != bestNamed)
                return named;
            if (dx != bestDx)
                return dx;
        }
        if (cur.ChangedAgeMs != best.ChangedAgeMs)
            return cur.ChangedAgeMs < best.ChangedAgeMs;
        if (named != bestNamed)
            return named;
        return cur.Market > best.Market;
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
        string feed = part.Length >= 5 && FeedName.LooksLikeFeed(part[4]) ? part[4] : "";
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

    /// <summary>
    /// 1.0.9：一个读数一行。其他仍在更新的行情源写在前面，主读数写在最后一行——
    /// 1.0.8 及更早的监视器只看最后一行，照旧拿到主读数；新监视器把各行合起来显示。
    /// 同一次写入各行 seq 相同。名字一样的只留最近变过的；没名字的也写（显示为“未知”），额外行最多 3 行。
    /// 1.0.10：不再要求 Moved（新发现的源第一秒也要能进多行显示）。
    /// </summary>
    static void WriteLive(string state, LiveSample sample, IReadOnlyList<LiveSample>? all = null)
    {
        lock (LiveGate)
        {
            long seq = ++_seq;
            var text = new StringBuilder();
            var used = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (!string.IsNullOrEmpty(sample.Feed))
                used.Add(sample.Feed);
            int extra = 0;
            if (all != null)
            {
                foreach (var other in all.Where(o => !ReferenceEquals(o, sample)).OrderBy(o => o.ChangedAgeMs))
                {
                    if (other.Market <= 0 || other.ChangedAgeMs > StaleMs || extra >= 3)
                        continue;
                    // 有名字的同名只留一行；没名字的照样写，监视器显示为“未知”
                    if (!string.IsNullOrEmpty(other.Feed) && !used.Add(other.Feed))
                        continue;
                    text.Append(LiveLine("ok", other, seq));
                    extra++;
                }
            }
            text.Append(LiveLine(state, sample, seq));
            TryAtomicWrite(Path.Combine(Path.GetTempPath(), LiveName), text.ToString());
        }
    }

    static string LiveLine(string state, LiveSample sample, long seq)
    {
        string orders = sample.Orders > 0 ? sample.Orders.ToString() : "";
        // 1.0.8 起始终写满 9 列；feed/last/peak 读不到就空。
        return string.Join('\t',
            sample.Stamp,
            sample.Market.ToString(),
            orders,
            state,
            seq.ToString(),
            sample.ChangedAgeMs.ToString(),
            sample.Feed ?? "",
            sample.Last is int last ? last.ToString() : "",
            sample.Peak is int peak ? peak.ToString() : "") + "\n";
    }

    /// <summary>没有读数时也每秒写一行状态，监视器据此知道探针活着、卡在哪一步。</summary>
    static void WriteState(string state)
    {
        lock (LiveGate)
        {
            // 状态行也补齐到 9 列
            string line = string.Join('\t', DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff"), "", "", state,
                (++_seq).ToString(), "", "", "", "") + "\n";
            TryAtomicWrite(Path.Combine(Path.GetTempPath(), LiveName), line);
        }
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

    /// <summary>完整查找期间每秒写 scanning，避免 LIVE_ALIVE_SEC 把探针判死。</summary>
    sealed class LiveBeat : IDisposable
    {
        readonly CancellationTokenSource _cts = new();
        readonly Thread _thread;

        LiveBeat()
        {
            _thread = new Thread(Run) { IsBackground = true, Name = "LiveProbeBeat", Priority = ThreadPriority.BelowNormal };
            _thread.Start();
        }

        internal static LiveBeat Scanning() => new();

        void Run()
        {
            while (!_cts.Token.WaitHandle.WaitOne(1000))
            {
                try { WriteState("scanning"); }
                catch { }
            }
        }

        public void Dispose()
        {
            _cts.Cancel();
            try { _thread.Join(2000); } catch { }
            _cts.Dispose();
        }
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

    sealed record LiveSample(string Stamp, int Market, int Orders, long ChangedAgeMs, string Feed = "", int? Last = null, int? Peak = null, bool Moved = false, ulong Obj = 0)
    {
        internal static LiveSample None { get; } = new("", 0, 0, 0);
    }

    readonly record struct Seen(double Market, double Orders, long ChangedAt, bool Moved);
}
