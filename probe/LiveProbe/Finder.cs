using System.Diagnostics;
using System.Runtime.InteropServices;
using Microsoft.Diagnostics.Runtime;

/// <summary>
/// 找到行情延迟对象。诊断会话只用来拿方法表和字段偏移，随即放开。
/// 随后按大约 60MB/s 读代际堆，读一块让一块，避免把机器打满。
/// 读到正数，或者已经有两个有效对象，就停。命中的段一并返回。
/// exclude 里是已确认不再更新的旧对象地址，扫描时跳过它们，继续往后找（1.0 修复 S2）。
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
        if (!TryPrepare(pid, out var shape, out var ranges, out var feeds, out var extras))
            return ScanResult.Empty;
        var result = Scan(handle, shape, ranges, exclude, feeds, extras);
        return result;
    }

    static bool TryPrepare(
        int pid, out Shape shape, out List<(ulong Start, ulong End)> ranges,
        out Dictionary<ulong, string> feeds, out Dictionary<ulong, Extras> extras)
    {
        shape = default;
        ranges = new List<(ulong, ulong)>();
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
            // 1.0.8：趁诊断会话还在，尽量认出每个 ConnectorLatencyAdapter 对应的连接器名，
            // 以及能稳妥读到的 last / peak（读不到就空着，不猜）。
            DiscoverFeeds(runtime, shape.Mt, feeds, extras);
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
    /// 1.0.8：用 ClrMD 枚举 ConnectorLatencyAdapter，按字段名启发式取连接器名和 last/peak。
    /// 名字对不上或读失败时静默跳过，不影响原有按方法表扫堆的路径。
    /// </summary>
    static void DiscoverFeeds(
        ClrRuntime runtime, ulong mt,
        Dictionary<ulong, string> feeds, Dictionary<ulong, Extras> extras)
    {
        ClrHeap? heap;
        try { heap = runtime.Heap; }
        catch { return; }
        if (heap == null || !heap.CanWalkHeap)
            return;
        int seen = 0;
        try
        {
            foreach (ClrObject obj in heap.EnumerateObjects())
            {
                if (!obj.IsValid || obj.Type == null || obj.Type.MethodTable != mt)
                    continue;
                seen++;
                string? name = NameFrom(obj);
                if (!string.IsNullOrEmpty(name))
                    feeds[obj.Address] = Sanitize(name!);
                var extra = ExtrasFrom(obj);
                if (extra.Last.HasValue || extra.Peak.HasValue || extra.Median.HasValue)
                    extras[obj.Address] = extra;
            }
        }
        catch (Exception ex)
        {
            Log("feed discover: " + ex.GetType().Name + ": " + ex.Message);
        }
        Log($"feed walk adapters={seen} named={feeds.Count}");
    }

    static string? NameFrom(ClrObject obj)
    {
        if (obj.Type == null)
            return null;
        // 直接的字符串字段（Name / Title / …）
        foreach (ClrInstanceField field in obj.Type.Fields)
        {
            if (!field.IsObjectReference)
                continue;
            string fname = field.Name ?? "";
            if (!IsNameish(fname))
                continue;
            try
            {
                if (field.Type?.Name == "System.String")
                {
                    string? s = obj.ReadStringField(fname);
                    if (LooksLikeFeed(s))
                        return s;
                }
            }
            catch { }
        }
        // 引用字段再挖一层 Name / ConnectorName（连接器对象）
        foreach (ClrInstanceField field in obj.Type.Fields)
        {
            if (!field.IsObjectReference)
                continue;
            string fname = field.Name ?? "";
            try
            {
                ClrObject child = obj.ReadObjectField(fname);
                if (!child.IsValid || child.Type == null || child.IsNull)
                    continue;
                string? s = StringProps(child);
                if (LooksLikeFeed(s))
                    return s;
                // 再往下挖一层（例如 Adapter → Manager → Connector）
                foreach (ClrInstanceField sub in child.Type.Fields)
                {
                    if (!sub.IsObjectReference)
                        continue;
                    try
                    {
                        ClrObject grand = child.ReadObjectField(sub.Name ?? "");
                        if (!grand.IsValid || grand.IsNull)
                            continue;
                        s = StringProps(grand);
                        if (LooksLikeFeed(s))
                            return s;
                    }
                    catch { }
                }
            }
            catch { }
        }
        return null;
    }

    static string? StringProps(ClrObject obj)
    {
        if (obj.Type == null)
            return null;
        foreach (ClrInstanceField field in obj.Type.Fields)
        {
            if (!field.IsObjectReference || field.Type?.Name != "System.String")
                continue;
            string fname = field.Name ?? "";
            if (!IsNameish(fname) && !fname.Contains("connector", StringComparison.OrdinalIgnoreCase))
                continue;
            try
            {
                string? s = obj.ReadStringField(fname);
                if (LooksLikeFeed(s))
                    return s;
            }
            catch { }
        }
        return null;
    }

    static bool IsNameish(string name) =>
        name.Contains("name", StringComparison.OrdinalIgnoreCase)
        || name.Contains("title", StringComparison.OrdinalIgnoreCase)
        || name.Contains("caption", StringComparison.OrdinalIgnoreCase)
        || name.Equals("Id", StringComparison.OrdinalIgnoreCase);

    static bool LooksLikeFeed(string? s)
    {
        if (string.IsNullOrWhiteSpace(s))
            return false;
        s = s.Trim();
        if (s.Length is < 2 or > 120)
            return false;
        // 明显不是连接器名的托管类型名等丢掉
        if (s.Contains("Latency", StringComparison.OrdinalIgnoreCase) && s.Contains("."))
            return false;
        if (s.StartsWith("OFT.", StringComparison.Ordinal) || s.StartsWith("ATAS.", StringComparison.Ordinal))
            return false;
        return true;
    }

    static string Sanitize(string s) =>
        s.Replace('\t', ' ').Replace('\r', ' ').Replace('\n', ' ').Trim();

    /// <summary>
    /// 在 Adapter 及其一跳引用上找名字像 Last / Peak / Median 的数值字段。
    /// TimeSpan 按 TotalMilliseconds；double/float 直接取。读不到或离谱就当没有。
    /// </summary>
    static Extras ExtrasFrom(ClrObject obj)
    {
        int? last = null, peak = null, median = null;
        CollectNumeric(obj, ref last, ref peak, ref median, depth: 0);
        return new Extras(last, peak, median);
    }

    static void CollectNumeric(ClrObject obj, ref int? last, ref int? peak, ref int? median, int depth)
    {
        if (!obj.IsValid || obj.Type == null || depth > 2)
            return;
        foreach (ClrInstanceField field in obj.Type.Fields)
        {
            string fname = field.Name ?? "";
            try
            {
                if (IsNumericElement(field.ElementType))
                {
                    int? ms = ReadNumericMs(obj, fname, field.ElementType);
                    if (ms == null)
                        continue;
                    AssignExtra(fname, ms.Value, ref last, ref peak, ref median);
                }
                else if (field.IsObjectReference && depth < 2)
                {
                    if (field.Type?.IsValueType == true)
                        continue;
                    ClrObject child = obj.ReadObjectField(fname);
                    if (child.IsValid && !child.IsNull)
                        CollectNumeric(child, ref last, ref peak, ref median, depth + 1);
                }
            }
            catch { }
        }
    }

    static void AssignExtra(string fname, int ms, ref int? last, ref int? peak, ref int? median)
    {
        if (ms is < 0 or > 3_600_000)
            return;
        if (fname.Contains("last", StringComparison.OrdinalIgnoreCase) && last == null)
            last = ms;
        else if (fname.Contains("peak", StringComparison.OrdinalIgnoreCase) && peak == null)
            peak = ms;
        else if (fname.Contains("median", StringComparison.OrdinalIgnoreCase) && median == null)
            median = ms;
    }

    static bool IsNumericElement(ClrElementType et) =>
        et is ClrElementType.Double or ClrElementType.Float or ClrElementType.Int32 or ClrElementType.Int64;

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
                        slots.Add(new Slot(obj, shape.Mt, shape.MarketOff, shape.OrdersOff, feed, extra.Last, extra.Peak, extra.Median));
                        if (!hitRanges.Contains((start, end)))
                            hitRanges.Add((start, end));
                        // 正数可以直接用。还是 0 时，两个对象到手也就够了：
                        // 它们相距大约 20KB，剩下的堆里没有第三个。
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

internal readonly record struct Extras(int? Last, int? Peak, int? Median);

internal readonly record struct ScanResult(List<Slot> Slots, Shape Shape, List<(ulong Start, ulong End)> Ranges)
{
    internal static ScanResult Empty { get; } = new(new List<Slot>(), default, new List<(ulong, ulong)>());
}

/// <summary>1.0.8：Feed / Last / Peak / Median 能认出就带上；认不出保持空，不猜。</summary>
internal readonly record struct Slot(
    ulong Obj, ulong Mt, int MarketOff, int OrdersOff,
    string Feed = "", int? Last = null, int? Peak = null, int? Median = null);
