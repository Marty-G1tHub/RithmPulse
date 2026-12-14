/// <summary>
/// 1.0.9：连接器名白名单和 last/peak 合理性判断。纯逻辑，不碰进程内存，--selftest 会跑一遍。
/// 与 Python 端 parse.looks_like_feed 保持同一套规则。
/// </summary>
internal static class FeedName
{
    static readonly string[] Keywords = { "dxfeed", "rithmic", "thetradingpit", "prop data" };

    /// <summary>
    /// 只有含 dxFeed / Rithmic / TheTradingPit / prop Data 关键词的才算连接器名。
    /// AX 这类短码、托管类型名、Latency* 路径、URL / 主机名 / 文件路径一律不要。
    /// </summary>
    internal static bool LooksLikeFeed(string? s)
    {
        if (string.IsNullOrWhiteSpace(s))
            return false;
        s = s.Trim();
        if (s.Length is < 4 or > 120)
            return false;
        string low = s.ToLowerInvariant();
        bool keyword = false;
        foreach (var k in Keywords)
            if (low.Contains(k))
                keyword = true;
        if (!keyword)
            return false;
        if (low.Contains("latency"))
            return false;
        if (low.Contains("://") || s.Contains('\\') || s.Contains('/') || s.Contains('`') || s.Contains('<'))
            return false;
        // 主机名（get-prod-dxlink-rt.dxfeed.com）和托管类型名（OFT.DxFeed.DxFeedConnector）都没有空格又带点
        if (!s.Contains(' ') && s.Contains('.'))
            return false;
        if (s.StartsWith("OFT.", StringComparison.Ordinal) || s.StartsWith("ATAS.", StringComparison.Ordinal)
            || s.StartsWith("System.", StringComparison.Ordinal))
            return false;
        foreach (char c in s)
            if (char.IsControl(c))
                return false;
        return true;
    }

    /// <summary>托管类型名里带 DxFeed / Rithmic 时给出归类，用作名字的旁证。</summary>
    internal static string KindOfType(string? typeName)
    {
        string low = (typeName ?? "").ToLowerInvariant();
        if (low.Contains("dxfeed") || low.Contains("thetradingpit"))
            return "dxFeed";
        if (low.Contains("rithmic"))
            return "Rithmic";
        return "";
    }

    internal static string KindOf(string? name)
    {
        string low = (name ?? "").ToLowerInvariant();
        if (low.Contains("dxfeed") || low.Contains("thetradingpit") || low.Contains("prop data"))
            return "dxFeed";
        if (low.Contains("rithmic"))
            return "Rithmic";
        return "";
    }

    /// <summary>字段名同时像“最后/峰值”和“延迟”才收；混淆过的短名一律不收。</summary>
    internal static string ExtraKind(string? fieldName)
    {
        string low = (fieldName ?? "").ToLowerInvariant();
        bool latency = low.Contains("latency") || low.Contains("delay");
        if (low.Contains("median"))
            return "median";
        if (!latency)
            return "";
        if (low.Contains("last"))
            return "last";
        if (low.Contains("peak") || low.Contains("max"))
            return "peak";
        return "";
    }

    /// <summary>
    /// last/peak 合理性：≤1 ms 或比 market 小一个数量级以上的当作误读丢掉；peak 不应明显小于 market。
    /// </summary>
    internal static int? PlausibleLast(int? last, int market)
    {
        if (last is not int v || v <= 1 || v > 3_600_000)
            return null;
        if (market > 20 && v * 10L < market)
            return null;
        if (market > 0 && v > market * 100L)
            return null;
        return v;
    }

    internal static int? PlausiblePeak(int? peak, int market)
    {
        if (peak is not int v || v <= 1 || v > 3_600_000)
            return null;
        if (market > 0 && v * 2L < market)
            return null;
        if (market > 0 && v > market * 100L)
            return null;
        return v;
    }

    /// <summary>--selftest：CI 上跑，规则改坏了就构建失败。</summary>
    internal static int SelfTest()
    {
        int bad = 0;
        void Check(bool ok, string what)
        {
            if (!ok)
            {
                bad++;
                Console.Error.WriteLine("selftest FAIL: " + what);
            }
        }
        foreach (var good in new[] { "dxFeed prop Data", "Rithmic[Apex]", "TheTradingPit dxFeed", "Rithmic", "Prop Data feed" })
            Check(LooksLikeFeed(good), "accept " + good);
        foreach (var no in new[] { "AX", "ax", "", " ", "dx", "A1B2", "Id", "OFT.DxFeed.DxFeedConnector",
                     "OFT.Platform.Managers.Connections.ConnectorLatencyAdapter", "LatencyValue<Double>",
                     "dxFeed latency manager", "get-prod-dxlink-rt.dxfeed.com", "wss://demo.dxfeed.com/webservice",
                     "C:\\ATAS\\Rithmic.dll", new string('x', 121) + "dxfeed" })
            Check(!LooksLikeFeed(no), "reject " + no);
        Check(KindOf("TheTradingPit dxFeed") == "dxFeed", "kind TheTradingPit");
        Check(KindOf("Rithmic[Apex]") == "Rithmic", "kind Rithmic");
        Check(KindOf("AX") == "", "kind AX");
        Check(KindOfType("OFT.DxFeed.Connector") == "dxFeed", "type dxFeed");
        Check(ExtraKind("a") == "" && ExtraKind("_last") == "" && ExtraKind("LastLatency") == "last"
              && ExtraKind("<PeakLatency>k__BackingField") == "peak" && ExtraKind("_median") == "median", "extra kind");
        Check(PlausibleLast(1, 109) == null, "last=1 vs 109 dropped");
        Check(PlausibleLast(95, 109) == 95, "last=95 kept");
        Check(PlausiblePeak(40, 109) == null && PlausiblePeak(300, 109) == 300, "peak sanity");
        bad += Rescan.SelfTest();
        bad += SlotCache.SelfTest();
        Console.WriteLine(bad == 0 ? "selftest ok" : $"selftest failed={bad}");
        return bad == 0 ? 0 : 1;
    }
}
