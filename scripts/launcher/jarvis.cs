// jarvis.exe: starts JARVIS without a console, keeps it running, and gives it an icon next to the clock.
// Built by start_jarvis.bat with the C# compiler that comes with Windows, so only C# 5 here.
// It holds no keys, needs no administrator rights, and only ever starts the Python inside its own folder.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("JARVIS")]
[assembly: AssemblyProduct("JARVIS")]
[assembly: AssemblyVersion("1.0.0.0")]

static class Launcher
{
    const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run", Name = "JARVIS";
    const int Busy = 3; // the exit code for "another copy has the port"
    const long LogLimit = 2000000;
    static readonly string Exe = Assembly.GetExecutingAssembly().Location;
    static readonly string Root = Path.GetDirectoryName(Exe);
    static readonly string LogFile = Path.Combine(Root, "data", "jarvis.log");
    static readonly List<DateTime> crashes = new List<DateTime>();
    static readonly object gate = new object();
    static Process jarvis;
    static StreamWriter log;
    static long written;
    static bool quitting;
    static NotifyIcon icon;
    static Control ui; // brings events from other threads to this one

    [STAThread]
    static int Main(string[] args)
    {
        if (Array.IndexOf(args, "--autostart") >= 0) { SetAutostart(true); return 0; }
        bool background = Array.IndexOf(args, "--background") >= 0, first;
        using (var open = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\JARVIS-open"))
        using (new Mutex(true, @"Local\JARVIS", out first))
        {
            if (!first) { if (!background) open.Set(); return 0; } // already on: just show its screen
            string python = Path.Combine(Root, ".venv", "Scripts", "python.exe");
            if (!File.Exists(python))
            {
                Say("JARVIS isn't installed in this folder yet. Double-click start_jarvis.bat once; it sets everything up.");
                return 1;
            }
            Directory.CreateDirectory(Path.GetDirectoryName(LogFile));
            Application.EnableVisualStyles();
            ui = new Control();
            IntPtr made = ui.Handle;
            var auto = new MenuItem("Start with Windows", delegate { SetAutostart(!Autostart()); });
            var menu = new ContextMenu(new[] { new MenuItem("Open the screen", delegate { Send("/window"); }), auto,
                                               new MenuItem("-"), new MenuItem("Quit JARVIS", delegate { Quit(); }) });
            menu.MenuItems[0].DefaultItem = true;
            menu.Popup += delegate { auto.Checked = Autostart(); };
            icon = new NotifyIcon { Icon = Icon.ExtractAssociatedIcon(Exe), Text = "JARVIS", ContextMenu = menu, Visible = true };
            icon.DoubleClick += delegate { Send("/window"); };
            ThreadPool.RegisterWaitForSingleObject(open, delegate { ui.BeginInvoke((Action)(delegate { Send("/window"); })); }, null, -1, false);
            Start(python, background);
            icon.ShowBalloonTip(5000, "JARVIS is starting", "It takes about half a minute. Then just say \"Jarvis\".", ToolTipIcon.None);
            Application.Run();
            icon.Dispose();
            return Environment.ExitCode;
        }
    }

    static void Start(string python, bool background)
    {
        lock (gate) NewLog();
        // -E and -s: nothing from outside this folder may slip code into it
        var how = new ProcessStartInfo(python, "-E -s -X utf8 -u -m jarvis --managed" + (background ? " --no-ui" : ""))
        {
            WorkingDirectory = Root, UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true,
            RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        jarvis = new Process { StartInfo = how, EnableRaisingEvents = true };
        jarvis.OutputDataReceived += Write;
        jarvis.ErrorDataReceived += Write;
        jarvis.Exited += delegate { ui.BeginInvoke((Action)(delegate { Ended(python); })); };
        jarvis.Start();
        jarvis.BeginOutputReadLine();
        jarvis.BeginErrorReadLine();
    }

    static void Ended(string python)
    {
        int code = jarvis.ExitCode;
        if (quitting || code == 0) { Application.Exit(); return; }
        if (code == Busy) { Fail("Another copy of JARVIS is already running, started in a different way. Close that one first, then start this one again."); return; }
        crashes.RemoveAll(delegate(DateTime t) { return t < DateTime.UtcNow.AddMinutes(-10); });
        crashes.Add(DateTime.UtcNow);
        if (crashes.Count > 3) { Fail("JARVIS keeps stopping, so I've left it off. What went wrong is at the end of this file:\n" + LogFile); return; }
        icon.ShowBalloonTip(5000, "JARVIS stopped", "I'm starting it again.", ToolTipIcon.Warning);
        Start(python, true);
    }

    static void NewLog() // the one before stays, as jarvis.log.old
    {
        if (log != null) log.Dispose();
        if (File.Exists(LogFile)) File.Copy(LogFile, LogFile + ".old", true);
        log = new StreamWriter(LogFile, false, new UTF8Encoding(false)) { AutoFlush = true };
        written = 0;
    }

    static void Write(object sender, DataReceivedEventArgs line)
    {
        lock (gate)
        {
            if (line.Data == null) return;
            try // a full disk must not stop JARVIS
            {
                if ((written += line.Data.Length) > LogLimit) NewLog();
                log.WriteLine(DateTime.Now.ToString("dd MMM HH:mm:ss ") + line.Data);
            }
            catch (Exception) { }
        }
    }

    static void Send(string command)
    {
        try { jarvis.StandardInput.WriteLine(command); jarvis.StandardInput.Flush(); }
        catch (Exception) { } // it has just ended; Ended() deals with that
    }

    static void Quit()
    {
        quitting = true;
        icon.Visible = false;
        Send("/quit");
        var patience = new System.Windows.Forms.Timer { Interval = 15000 };
        patience.Tick += delegate
        {
            patience.Stop();
            string killer = Path.Combine(Environment.SystemDirectory, "taskkill.exe");
            using (Process.Start(new ProcessStartInfo(killer, "/PID " + jarvis.Id + " /T /F") { UseShellExecute = false, CreateNoWindow = true })) { }
        };
        patience.Start();
    }

    static bool Autostart()
    {
        using (var key = Registry.CurrentUser.OpenSubKey(RunKey)) return key != null && key.GetValue(Name) != null;
    }

    static void SetAutostart(bool on)
    {
        using (var key = Registry.CurrentUser.CreateSubKey(RunKey))
        {
            if (on) key.SetValue(Name, "\"" + Exe + "\" --background");
            else key.DeleteValue(Name, false);
        }
    }

    static void Fail(string what)
    {
        icon.Visible = false;
        Environment.ExitCode = 1;
        Say(what);
        Application.Exit();
    }

    static void Say(string what) { MessageBox.Show(what, "JARVIS", MessageBoxButtons.OK, MessageBoxIcon.Information); }
}
