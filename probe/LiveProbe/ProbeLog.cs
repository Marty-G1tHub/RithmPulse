using System.Text;

/// <summary>探针日志。超过 1MB 就轮转成 .1，只留一份旧的（1.0 修复 P7）。</summary>
internal static class ProbeLog
{
    const string Name = "ATASX-liveprobe.log";
    const long MaxBytes = 1024 * 1024;
    static readonly object Gate = new();

    internal static void Write(string text)
    {
        lock (Gate)
        {
            try
            {
                string path = Path.Combine(Path.GetTempPath(), Name);
                var info = new FileInfo(path);
                if (info.Exists && info.Length > MaxBytes)
                    File.Move(path, path + ".1", overwrite: true);
                File.AppendAllText(path, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss ") + text + Environment.NewLine, Encoding.UTF8);
            }
            catch { }
        }
    }
}
