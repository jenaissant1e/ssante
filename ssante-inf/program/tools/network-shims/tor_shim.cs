// tor.exe shim. Resolves lock conflicts by killing any prior tor process
// bound to the same -f <torrc> or its DataDirectory, then launches the
// real tor-real.exe in a Job so a shim kill takes the child with it.
// .NET Framework 4.x compatible.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Management;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

internal static class TorShim
{
    private const int WAIT_LOCK_MS = 10000;
    private const int LOCK_POLL_MS = 100;
    private const int LOG_MAX_BYTES = 2 * 1024 * 1024;

    static string LogPath;

    static void Log(string msg)
    {
        try
        {
            string line = "[" + DateTime.UtcNow.ToString("o") + "] pid=" +
                          Process.GetCurrentProcess().Id + " " + msg + Environment.NewLine;
            if (LogPath != null)
            {
                try
                {
                    FileInfo fi = new FileInfo(LogPath);
                    if (fi.Exists && fi.Length > LOG_MAX_BYTES) fi.Delete();
                }
                catch { }
                File.AppendAllText(LogPath, line, Encoding.UTF8);
            }
        }
        catch { }
    }

    static int Main(string[] args)
    {
        try
        {
            string exeDir = Path.GetDirectoryName(Process.GetCurrentProcess().MainModule.FileName);
            string realExe = Path.Combine(exeDir, "tor-real.exe");
            if (!File.Exists(realExe))
            {
                Console.Error.WriteLine("tor-shim: tor-real.exe not found at " + realExe);
                return 2;
            }

            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i];
                if (a == "--version" || a == "-h" || a == "--help" ||
                    a == "--list-torrc-options" || a == "--list-deprecated-options" ||
                    a == "--library-versions" || a == "--hash-password" ||
                    a == "--keygen" || a == "--dump-config" || a == "--verify-config")
                {
                    return RunPassthrough(realExe, args);
                }
            }

            string torrcPath = null;
            for (int i = 0; i < args.Length - 1; i++)
            {
                if (args[i] == "-f") { torrcPath = args[i + 1]; break; }
            }

            string dataDir = null;
            if (torrcPath != null && File.Exists(torrcPath))
            {
                try
                {
                    string torrcDir = Path.GetDirectoryName(Path.GetFullPath(torrcPath));
                    LogPath = Path.Combine(torrcDir, "tor-shim.log");
                    foreach (string raw in File.ReadAllLines(torrcPath))
                    {
                        string line = raw.Trim();
                        if (line.StartsWith("DataDirectory", StringComparison.OrdinalIgnoreCase))
                        {
                            string rest = line.Substring("DataDirectory".Length).Trim().Trim('"');
                            dataDir = rest.Replace('/', '\\');
                            break;
                        }
                    }
                }
                catch (Exception ex) { Log("torrc parse err: " + ex.Message); }
            }

            Log("start args=[" + string.Join(" ", args) + "] torrc=" + (torrcPath ?? "<none>") + " dataDir=" + (dataDir ?? "<none>"));

            KillStaleTors(torrcPath, dataDir);
            if (dataDir != null) WaitForLockRelease(Path.Combine(dataDir, "lock"), WAIT_LOCK_MS);

            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = realExe;
            psi.Arguments = JoinArgs(args);
            psi.UseShellExecute = false;
            psi.RedirectStandardOutput = true;
            psi.RedirectStandardError = true;
            psi.CreateNoWindow = true;

            using (Job job = new Job())
            using (Process child = new Process())
            {
                child.StartInfo = psi;
                child.EnableRaisingEvents = false;

                child.OutputDataReceived += delegate(object s, DataReceivedEventArgs e) { if (e.Data != null) Console.Out.WriteLine(e.Data); };
                child.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e) { if (e.Data != null) Console.Error.WriteLine(e.Data); };

                if (!child.Start()) { Log("child failed to start"); return 3; }
                Log("child pid=" + child.Id + " args=" + psi.Arguments);

                try { job.AssignProcess(child); }
                catch (Exception ex) { Log("job assign failed: " + ex.Message); }

                child.BeginOutputReadLine();
                child.BeginErrorReadLine();

                Console.CancelKeyPress += delegate(object s, ConsoleCancelEventArgs e)
                {
                    e.Cancel = true;
                    try { if (!child.HasExited) child.Kill(); } catch { }
                };

                child.WaitForExit();
                child.WaitForExit(2000);

                Log("child exit=" + child.ExitCode);
                return child.ExitCode;
            }
        }
        catch (Exception ex)
        {
            try { Console.Error.WriteLine("tor-shim fatal: " + ex); } catch { }
            Log("fatal: " + ex);
            return 1;
        }
    }

    static int RunPassthrough(string realExe, string[] args)
    {
        ProcessStartInfo psi = new ProcessStartInfo();
        psi.FileName = realExe;
        psi.Arguments = JoinArgs(args);
        psi.UseShellExecute = false;
        psi.RedirectStandardOutput = true;
        psi.RedirectStandardError = true;
        psi.CreateNoWindow = true;
        using (Process child = new Process())
        {
            child.StartInfo = psi;
            child.OutputDataReceived += delegate(object s, DataReceivedEventArgs e) { if (e.Data != null) Console.Out.WriteLine(e.Data); };
            child.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e) { if (e.Data != null) Console.Error.WriteLine(e.Data); };
            if (!child.Start()) return 3;
            child.BeginOutputReadLine();
            child.BeginErrorReadLine();
            child.WaitForExit();
            child.WaitForExit(500);
            return child.ExitCode;
        }
    }

    static string JoinArgs(string[] args)
    {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < args.Length; i++)
        {
            if (i > 0) sb.Append(' ');
            sb.Append(QuoteArg(args[i]));
        }
        return sb.ToString();
    }

    // CommandLineToArgvW compatible quoting.
    static string QuoteArg(string a)
    {
        if (a == null) return "\"\"";
        if (a.Length > 0 && a.IndexOfAny(new char[] { ' ', '\t', '"', '\n', '\v' }) < 0) return a;
        StringBuilder sb = new StringBuilder();
        sb.Append('"');
        int bs = 0;
        foreach (char c in a)
        {
            if (c == '\\') { bs++; continue; }
            if (c == '"') { sb.Append('\\', 2 * bs + 1); bs = 0; sb.Append('"'); continue; }
            if (bs > 0) { sb.Append('\\', bs); bs = 0; }
            sb.Append(c);
        }
        if (bs > 0) sb.Append('\\', 2 * bs);
        sb.Append('"');
        return sb.ToString();
    }

    static void KillStaleTors(string torrcPath, string dataDir)
    {
        int mine = Process.GetCurrentProcess().Id;
        string torrcNorm = torrcPath != null ? Path.GetFullPath(torrcPath).ToLowerInvariant() : null;
        string dataNorm = dataDir != null ? Path.GetFullPath(dataDir).ToLowerInvariant().TrimEnd('\\') : null;
        string dataNormFwd = dataNorm != null ? dataNorm.Replace('\\', '/') : null;

        List<uint> victims = new List<uint>();
        try
        {
            using (ManagementObjectSearcher searcher = new ManagementObjectSearcher(
                "SELECT ProcessId, Name, CommandLine FROM Win32_Process WHERE Name='tor.exe' OR Name='tor-real.exe'"))
            {
                foreach (ManagementObject mo in searcher.Get())
                {
                    uint pid = (uint)mo["ProcessId"];
                    if ((int)pid == mine) continue;
                    string cl = ((mo["CommandLine"] as string) ?? "").ToLowerInvariant();
                    bool match = false;
                    if (torrcNorm != null && cl.Contains(torrcNorm)) match = true;
                    if (!match && dataNorm != null && cl.Contains(dataNorm)) match = true;
                    if (!match && dataNormFwd != null && cl.Contains(dataNormFwd)) match = true;
                    if (match) victims.Add(pid);
                }
            }
        }
        catch (Exception ex) { Log("wmi scan err: " + ex.Message); }

        foreach (uint pid in victims)
        {
            Process p = null;
            try { p = Process.GetProcessById((int)pid); }
            catch { /* already gone (likely killed by its parent shim's Job) */ continue; }
            if (p.HasExited) { try { p.Dispose(); } catch { } continue; }
            Log("killing stale tor pid=" + pid + " exe=" + SafeMainModule(p));
            try { p.Kill(); } catch (Exception ex) {
                // Access denied often means Windows killed the process between
                // our WMI scan and the Kill() call. Only log if it is still alive.
                try { if (!p.HasExited) Log("kill err: " + ex.Message); } catch { }
            }
            try { p.WaitForExit(5000); } catch { }
            try { p.Dispose(); } catch { }
        }
    }

    static string SafeMainModule(Process p) { try { return p.MainModule.FileName; } catch { return "<denied>"; } }

    static void WaitForLockRelease(string lockPath, int timeoutMs)
    {
        if (string.IsNullOrEmpty(lockPath)) return;
        DateTime deadline = DateTime.UtcNow.AddMilliseconds(timeoutMs);
        while (DateTime.UtcNow < deadline)
        {
            if (!File.Exists(lockPath)) { Log("lock gone"); return; }
            try
            {
                using (FileStream fs = File.Open(lockPath, FileMode.Open, FileAccess.ReadWrite, FileShare.None)) { }
                Log("lock openable");
                try { File.Delete(lockPath); } catch { }
                return;
            }
            catch { }
            Thread.Sleep(LOCK_POLL_MS);
        }
        Log("lock still held after " + timeoutMs + "ms, proceeding");
        try { File.Delete(lockPath); } catch { }
    }
}

internal sealed class Job : IDisposable
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr CreateJobObject(IntPtr lpJobAttributes, string lpName);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool SetInformationJobObject(IntPtr hJob, int infoClass, IntPtr lpJobInfo, uint cbInfo);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool CloseHandle(IntPtr h);

    const int JobObjectExtendedLimitInformation = 9;
    const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000;

    [StructLayout(LayoutKind.Sequential)]
    struct IO_COUNTERS { public ulong a, b, c, d, e, f; }
    [StructLayout(LayoutKind.Sequential)]
    struct JOBOBJECT_BASIC_LIMIT_INFORMATION
    {
        public long PerProcessUserTimeLimit;
        public long PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize;
        public UIntPtr MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass;
        public uint SchedulingClass;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    {
        public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
        public IO_COUNTERS IoInfo;
        public UIntPtr ProcessMemoryLimit;
        public UIntPtr JobMemoryLimit;
        public UIntPtr PeakProcessMemoryUsed;
        public UIntPtr PeakJobMemoryUsed;
    }

    IntPtr handle;

    public Job()
    {
        handle = CreateJobObject(IntPtr.Zero, null);
        if (handle == IntPtr.Zero) throw new InvalidOperationException("CreateJobObject failed: " + Marshal.GetLastWin32Error());
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION ex = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
        ex.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        int size = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
        IntPtr buf = Marshal.AllocHGlobal(size);
        try
        {
            Marshal.StructureToPtr(ex, buf, false);
            if (!SetInformationJobObject(handle, JobObjectExtendedLimitInformation, buf, (uint)size))
                throw new InvalidOperationException("SetInformationJobObject failed: " + Marshal.GetLastWin32Error());
        }
        finally { Marshal.FreeHGlobal(buf); }
    }

    public void AssignProcess(Process p)
    {
        if (!AssignProcessToJobObject(handle, p.Handle))
            throw new InvalidOperationException("AssignProcessToJobObject failed: " + Marshal.GetLastWin32Error());
    }

    public void Dispose()
    {
        if (handle != IntPtr.Zero) { CloseHandle(handle); handle = IntPtr.Zero; }
    }
}
