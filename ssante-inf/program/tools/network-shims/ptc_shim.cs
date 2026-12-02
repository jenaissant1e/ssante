// ptc.exe shim. Kills any previous ptc-real.exe launched for the same
// -config <path> (Psiphon has no DataDirectory lock, but the app leaks
// prior launches on provider switch). Child runs in a Job so when the
// shim is killed the real ptc dies with it.
// .NET Framework 4.x compatible.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Management;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

internal static class PtcShim
{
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
                try { FileInfo fi = new FileInfo(LogPath); if (fi.Exists && fi.Length > LOG_MAX_BYTES) fi.Delete(); } catch { }
                File.AppendAllText(LogPath, line, Encoding.UTF8);
            }
        } catch { }
    }

    static int Main(string[] args)
    {
        try
        {
            string exeDir = Path.GetDirectoryName(Process.GetCurrentProcess().MainModule.FileName);
            string realExe = Path.Combine(exeDir, "ptc-real.exe");
            if (!File.Exists(realExe))
            {
                Console.Error.WriteLine("ptc-shim: ptc-real.exe not found at " + realExe);
                return 2;
            }

            string configPath = null;
            for (int i = 0; i < args.Length - 1; i++)
            {
                if (args[i] == "-config") { configPath = args[i + 1]; break; }
            }

            string runDir = null;
            if (configPath != null)
            {
                try
                {
                    runDir = Path.GetDirectoryName(Path.GetFullPath(configPath));
                    LogPath = Path.Combine(runDir, "ptc-shim.log");
                } catch { }
            }
            if (LogPath == null)
            {
                string fallback = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "ssante", "network", "psiphon");
                try { Directory.CreateDirectory(fallback); } catch { }
                LogPath = Path.Combine(fallback, "ptc-shim.log");
            }

            Log("start args=[" + string.Join(" ", args) + "] config=" + (configPath ?? "<none>"));

            KillStalePtcs(Process.GetCurrentProcess().Id);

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
                child.OutputDataReceived += delegate(object s, DataReceivedEventArgs e) { if (e.Data != null) Console.Out.WriteLine(e.Data); };
                child.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e) { if (e.Data != null) Console.Error.WriteLine(e.Data); };
                if (!child.Start()) { Log("child failed to start"); return 3; }
                Log("child pid=" + child.Id);
                try { job.AssignProcess(child); } catch (Exception ex) { Log("job assign: " + ex.Message); }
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
            try { Console.Error.WriteLine("ptc-shim fatal: " + ex); } catch { }
            Log("fatal: " + ex);
            return 1;
        }
    }

    static string JoinArgs(string[] args)
    {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < args.Length; i++) { if (i > 0) sb.Append(' '); sb.Append(QuoteArg(args[i])); }
        return sb.ToString();
    }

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

    static void KillStalePtcs(int mine)
    {
        List<uint> victims = new List<uint>();
        try
        {
            using (ManagementObjectSearcher s = new ManagementObjectSearcher(
                "SELECT ProcessId, Name FROM Win32_Process WHERE Name='ptc.exe' OR Name='ptc-real.exe' OR Name='psiphon-tunnel-core.exe'"))
            {
                foreach (ManagementObject mo in s.Get())
                {
                    uint pid = (uint)mo["ProcessId"];
                    if ((int)pid == mine) continue;
                    victims.Add(pid);
                }
            }
        }
        catch (Exception ex) { Log("wmi: " + ex.Message); }

        foreach (uint pid in victims)
        {
            Process p = null;
            try { p = Process.GetProcessById((int)pid); }
            catch { continue; }
            if (p.HasExited) { try { p.Dispose(); } catch { } continue; }
            Log("killing stale ptc pid=" + pid);
            try { p.Kill(); } catch (Exception ex) {
                try { if (!p.HasExited) Log("kill err: " + ex.Message); } catch { }
            }
            try { p.WaitForExit(5000); } catch { }
            try { p.Dispose(); } catch { }
        }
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

    [StructLayout(LayoutKind.Sequential)] struct IO_COUNTERS { public ulong a, b, c, d, e, f; }
    [StructLayout(LayoutKind.Sequential)] struct JOBOBJECT_BASIC_LIMIT_INFORMATION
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
    [StructLayout(LayoutKind.Sequential)] struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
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

    public void Dispose() { if (handle != IntPtr.Zero) { CloseHandle(handle); handle = IntPtr.Zero; } }
}
