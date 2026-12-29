// HandMotion Studio installer. Built by installer\build.cmd with the C# 5 compiler that is part of Windows.
// It downloads what is missing from the official sites, checks every program against a fixed SHA-256,
// fetches the app from GitHub and lets start.cmd prepare the rest.
//
// HandMotionSetup.exe                      the window
// HandMotionSetup.exe /quiet [/dir=PATH] [/noblender] [/noshortcut] [/ref=BRANCH]   no window; exit code 0 = done
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("HandMotion Studio Setup")]
[assembly: AssemblyProduct("HandMotion Studio")]
[assembly: AssemblyVersion("1.0.0.0")]

class Package
{
    public string Id, Name, Url, Sha, File, Args;
    public bool Admin;
    public Func<bool> Present;
}

class Options
{
    public string Folder, Branch = "main";
    public bool Blender = true, Shortcut = true;
}

class SetupError : Exception { public SetupError(string text) : base(text) { } }

static class Program
{
    public static bool Korean = CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "ko";
    public static string T(string en, string ko) { return Korean ? ko : en; }

    [STAThread]
    static int Main(string[] args)
    {
        ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
        if (args.Length == 3 && args[0] == "/elevated") return Installer.Elevated(args[1], args[2]);
        var options = new Options { Folder = Installer.DefaultFolder() };
        bool quiet = false;
        foreach (var arg in args)
        {
            var a = arg.ToLowerInvariant();
            if (a == "/quiet") quiet = true;
            else if (a == "/noblender") options.Blender = false;
            else if (a == "/noshortcut") options.Shortcut = false;
            else if (a.StartsWith("/dir=")) options.Folder = arg.Substring(5).Trim('"');
            else if (a.StartsWith("/ref=")) options.Branch = arg.Substring(5);
            else return 2;
        }
        if (quiet)
        {
            try { new Installer(options, delegate { }, delegate { }).Run(); return 0; }
            catch (Exception) { return 1; }  // the reason is in the log
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new Window(options));
        return 0;
    }
}

class Installer
{
    public static readonly string Cache = Path.Combine(Path.GetTempPath(), "HandMotion-Setup");
    public static readonly string LogFile = Path.Combine(Cache, "setup.log");
    const string Repository = "https://github.com/ArgX2/HandMotion-Studio";

    static readonly Package[] Packages =
    {
        new Package {
            Id = "python", Name = "Python 3.13", File = "python-3.13.17-amd64.exe",
            Url = "https://www.python.org/ftp/python/3.13.17/python-3.13.17-amd64.exe",
            Sha = "5da012101ba2e17113a9a1cd901e9ce1441086f2b7ecb5de06ec94163899a190",
            Args = "/quiet InstallAllUsers=0 InstallLauncherAllUsers=0 Include_launcher=1 Include_test=0 PrependPath=0 AssociateFiles=0 Shortcuts=0",
            Present = delegate { return FindPython() != null; } },
        new Package {
            Id = "vc", Name = "Visual C++ Runtime", File = "VC_redist.x64.exe", Admin = true,
            Url = "https://download.visualstudio.microsoft.com/download/pr/78d061c5-9ef3-42ab-98ed-3309d1095dc4/9C02C9ED120F671B900E6B9471D890E3B2414117A7E53F4AE2E855466FA2B7C9/VC_redist.x64.exe",
            Sha = "9c02c9ed120f671b900e6b9471d890e3b2414117a7e53f4ae2e855466fa2b7c9",
            Args = "/install /quiet /norestart", Present = HasRuntime },
        new Package {
            Id = "node", Name = "Node.js 24", File = "node-v24.24.0-x64.msi", Admin = true,
            Url = "https://nodejs.org/dist/v24.24.0/node-v24.24.0-x64.msi",
            Sha = "50f26ad6f4edf20c2e85800d344addc9c8173b174c2920cb926d4514282622c6",
            Args = "", Present = HasNode },
        new Package {
            Id = "blender", Name = "Blender 5.3", File = "blender-5.3.1-windows-x64.msi", Admin = true,
            Url = "https://download.blender.org/release/Blender5.3/blender-5.3.1-windows-x64.msi",
            Sha = "7fee8f729b655c758097c70800d0e9c582f7308b6c619647d1cf0bfbe423e8b0",
            Args = "", Present = HasBlender },
    };

    readonly Options options;
    readonly Action<string> say;
    readonly Action<int> percent;  // 0..100, or -1 while the length is unknown
    volatile bool cancelled;
    volatile Process running;

    public Installer(Options options, Action<string> say, Action<int> percent)
    {
        this.options = options; this.percent = percent;
        this.say = delegate(string line) { Log(line); say(line); };
        Directory.CreateDirectory(Cache);
        File.WriteAllText(LogFile, DateTime.Now + " " + Environment.OSVersion + Environment.NewLine);
    }

    static string T(string en, string ko) { return Program.T(en, ko); }

    static void Log(string line)
    {
        lock (Cache) File.AppendAllText(LogFile, line + Environment.NewLine, Encoding.UTF8);
    }

    // -- what is there already -------------------------------------------------

    public static string DefaultFolder()
    {
        var here = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        return IsApp(here) ? here : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "HandMotion-Studio");
    }

    static bool IsApp(string folder)
    {
        return File.Exists(Path.Combine(folder, "start.cmd")) && File.Exists(Path.Combine(folder, @"src\api\server.py"));
    }

    /// 64-bit Python 3.13 from anyone who registers it (python.org, Astral, ...).
    static string FindPython()
    {
        foreach (var hive in new[] { RegistryHive.CurrentUser, RegistryHive.LocalMachine })
            using (var root = RegistryKey.OpenBaseKey(hive, RegistryView.Registry64))
            using (var makers = root.OpenSubKey(@"Software\Python"))
            {
                if (makers == null) continue;
                foreach (var maker in makers.GetSubKeyNames().OrderBy(n => n == "PythonCore" ? 0 : 1))
                    using (var tags = makers.OpenSubKey(maker))
                        foreach (var tag in tags.GetSubKeyNames())
                            using (var key = tags.OpenSubKey(tag))
                            using (var path = tags.OpenSubKey(tag + @"\InstallPath"))
                            {
                                if (path == null || !((key.GetValue("SysVersion") as string ?? tag) + ".").StartsWith("3.13.")) continue;
                                var exe = path.GetValue("ExecutablePath") as string;
                                var folder = path.GetValue("") as string;
                                if (string.IsNullOrEmpty(exe) && folder != null) exe = Path.Combine(folder, "python.exe");
                                if (exe != null && File.Exists(exe) && Read(exe, "-c \"import sys,platform;print(sys.version_info[:2]==(3,13) and platform.machine()=='AMD64')\"") == "True") return exe;
                            }
            }
        return null;
    }

    static bool HasRuntime()
    {
        using (var root = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
        using (var key = root.OpenSubKey(@"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\X64"))
            return key != null && Convert.ToInt32(key.GetValue("Installed", 0)) == 1 && Convert.ToInt32(key.GetValue("Minor", 0)) >= 40;
    }

    static bool HasNode()
    {
        RefreshPath();
        Version v;
        // The screen is built with Vite, which needs 20.19+ or 22.12+; npm must come with it.
        if (!Version.TryParse(Read("cmd.exe", "/d /c node -v").TrimStart('v'), out v)) return false;
        bool fits = v.Major == 20 ? v.Minor >= 19 : v.Major == 22 ? v.Minor >= 12 : v.Major > 22;
        return fits && Read("cmd.exe", "/d /c npm.cmd -v") != "";
    }

    static bool HasBlender()  // the places src/export/fbxio.py looks in
    {
        var own = Environment.GetEnvironmentVariable("HANDMOTION_BLENDER");
        if (!string.IsNullOrEmpty(own) && File.Exists(own)) return true;
        var root = Path.Combine(Environment.GetEnvironmentVariable("ProgramW6432") ?? Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Blender Foundation");
        return Directory.Exists(root) && Directory.GetDirectories(root, "Blender *").Any(d => File.Exists(Path.Combine(d, "blender.exe")));
    }

    static string Read(string file, string arguments)
    {
        try
        {
            var info = new ProcessStartInfo(file, arguments) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true };
            using (var p = Process.Start(info)) { var text = p.StandardOutput.ReadToEnd().Trim(); p.WaitForExit(); return p.ExitCode == 0 ? text : ""; }
        }
        catch (Exception) { return ""; }
    }

    /// Programs installed a moment ago are on the stored PATH, not on ours.
    static void RefreshPath()
    {
        var all = new[] { Environment.GetEnvironmentVariable("PATH"), Environment.GetEnvironmentVariable("PATH", EnvironmentVariableTarget.Machine), Environment.GetEnvironmentVariable("PATH", EnvironmentVariableTarget.User) };
        Environment.SetEnvironmentVariable("PATH", string.Join(";", all.Where(p => !string.IsNullOrEmpty(p)).SelectMany(p => p.Split(';')).Where(p => p != "").Distinct(StringComparer.OrdinalIgnoreCase)));
    }

    // -- the work ----------------------------------------------------------------

    public void Cancel()
    {
        cancelled = true;
        var p = running;
        try { if (p != null && !p.HasExited) Process.Start(new ProcessStartInfo("taskkill.exe", "/T /F /PID " + p.Id) { UseShellExecute = false, CreateNoWindow = true }); }
        catch (Exception) { }
    }

    void Check() { if (cancelled) throw new OperationCanceledException(); }

    public void Run()
    {
        try
        {
            if (!Environment.Is64BitOperatingSystem) throw new SetupError(T("64-bit Windows is required.", "64비트 Windows가 필요합니다."));
            var folder = options.Folder = Path.GetFullPath(options.Folder);
            CheckFolder(folder);
            say(T("Looking for the programs that are needed...", "필요한 프로그램을 확인하는 중..."));
            var missing = new List<Package>();
            foreach (var p in Packages)
            {
                if (p.Id == "blender" && !options.Blender) continue;
                bool there = p.Present();
                say("  " + p.Name + ": " + (there ? T("already installed", "이미 있음") : T("will be installed", "설치 예정")));
                if (!there) missing.Add(p);
                Check();
            }
            CheckSpace(folder, missing.Any(p => p.Id == "blender") ? 5 : 3);
            foreach (var p in missing) Fetch(p);
            foreach (var p in missing.Where(p => !p.Admin)) Launch(p);
            var admin = missing.Where(p => p.Admin).ToArray();
            if (admin.Length > 0) LaunchElevated(admin);
            RefreshPath();
            foreach (var p in missing)
                if (!p.Present()) throw new SetupError(p.Name + T(" was installed but cannot be found. Restart Windows and run this program again.", "을(를) 설치했지만 찾을 수 없습니다. Windows를 다시 시작한 뒤 이 프로그램을 한 번 더 실행하세요."));
            FetchApp(folder);
            Prepare(folder);
            if (options.Shortcut) Shortcut(folder);
            foreach (var p in missing) File.Delete(Path.Combine(Cache, p.File));
            percent(100);
            say(T("Done. HandMotion Studio is ready.", "설치가 끝났습니다. HandMotion Studio를 쓸 수 있습니다."));
        }
        catch (Exception e) { Log(e.ToString()); throw; }
    }

    static void CheckFolder(string folder)
    {
        if (Directory.Exists(folder) && !IsApp(folder) && Directory.EnumerateFileSystemEntries(folder).Any())
            throw new SetupError(T("This folder holds other files. Choose an empty or a new folder: ", "이 폴더에는 다른 파일이 있습니다. 비어 있거나 새로운 폴더를 고르세요: ") + folder);
    }

    static void CheckSpace(string folder, int gigabytes)
    {
        var drive = new DriveInfo(Path.GetPathRoot(folder));
        if (drive.AvailableFreeSpace < gigabytes * 1024L * 1024 * 1024)
            throw new SetupError(string.Format(T("Drive {0} needs {1} GB of free space.", "{0} 드라이브에 여유 공간이 {1}GB 필요합니다."), drive.Name, gigabytes));
    }

    static string Hash(Stream stream)
    {
        using (var sha = SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }

    void Fetch(Package p)
    {
        var target = Path.Combine(Cache, p.File);
        if (File.Exists(target)) using (var old = File.OpenRead(target)) if (Hash(old) == p.Sha) return;
        Download(p.Url, target, p.Name);
        string hash;
        using (var stream = File.OpenRead(target)) hash = Hash(stream);
        if (hash == p.Sha) return;
        File.Delete(target);
        throw new SetupError(p.Name + T(": the download does not match its checksum, so it was not used.", ": 받은 파일이 체크섬과 달라 사용하지 않았습니다."));
    }

    void Download(string url, string target, string name)
    {
        for (int attempt = 1; ; attempt++)
        {
            Check();
            say(string.Format(T("Downloading {0}...", "{0} 받는 중..."), name));
            try
            {
                var request = (HttpWebRequest)WebRequest.Create(url);
                request.UserAgent = "HandMotionSetup"; request.Timeout = 30000; request.ReadWriteTimeout = 30000;
                using (var response = request.GetResponse())
                using (var from = response.GetResponseStream())
                using (var to = File.Create(target))
                {
                    var buffer = new byte[1 << 16];
                    long total = response.ContentLength, done = 0;
                    int n, shown = -2;
                    while ((n = from.Read(buffer, 0, buffer.Length)) > 0)
                    {
                        Check();
                        to.Write(buffer, 0, n);
                        done += n;
                        int now = total > 0 ? (int)(100 * done / total) : -1;
                        if (now != shown) percent(shown = now);
                    }
                    if (total > 0 && done != total) throw new IOException("connection closed early");
                }
                return;
            }
            catch (Exception e)
            {
                if (!(e is WebException || e is IOException)) throw;
                Log(url + ": " + e.Message);
                if (attempt == 3) throw new SetupError(string.Format(T("{0} could not be downloaded. Check the internet connection. ({1})", "{0}을(를) 받지 못했습니다. 인터넷 연결을 확인하세요. ({1})"), name, e.Message));
                Thread.Sleep(2000);
            }
        }
    }

    /// Runs one installer. The file stays locked from the check to the end, so it cannot be swapped in between.
    static int Execute(Package p, string folder)
    {
        var file = Path.Combine(folder, p.File);
        using (var held = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.Read))
        {
            if (Hash(held) != p.Sha) return -1;
            var info = file.EndsWith(".msi")
                ? new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "msiexec.exe"), "/i \"" + file + "\" /qn /norestart")
                : new ProcessStartInfo(file, p.Args);
            info.UseShellExecute = false;
            using (var run = Process.Start(info)) { run.WaitForExit(); return run.ExitCode; }
        }
    }

    static bool Fine(int code) { return code == 0 || code == 3010 || code == 1641 || code == 1638; }  // done, done but restart, newer one present

    void Launch(Package p)
    {
        Check();
        say(string.Format(T("Installing {0}...", "{0} 설치 중..."), p.Name)); percent(-1);
        int code = Execute(p, Cache);
        Log(p.Id + " exit code " + code);
        if (!Fine(code)) throw Failed(p.Name, code);
    }

    static SetupError Failed(string name, int code)
    {
        return new SetupError(string.Format(T("{0} could not be installed (code {1}).", "{0}을(를) 설치하지 못했습니다(코드 {1})."), name, code)
            + (code == 1618 ? T(" Another installation is running; wait for it and try again.", " 다른 설치가 진행 중입니다. 끝난 뒤 다시 시도하세요.") : ""));
    }

    /// One administrator prompt for all programs that need it.
    void LaunchElevated(Package[] list)
    {
        Check();
        var names = string.Join(", ", list.Select(p => p.Name));
        say(string.Format(T("Installing {0}. Allow the Windows prompt; this takes a few minutes...", "{0} 설치 중. Windows 확인 창에서 허용해 주세요. 몇 분 걸립니다..."), names)); percent(-1);
        var info = new ProcessStartInfo(Application.ExecutablePath, "/elevated " + string.Join(",", list.Select(p => p.Id)) + " \"" + Cache + "\"") { UseShellExecute = true, Verb = "runas", WindowStyle = ProcessWindowStyle.Hidden };
        int code;
        try { using (var run = Process.Start(info)) { run.WaitForExit(); code = run.ExitCode; } }
        catch (System.ComponentModel.Win32Exception) { throw new SetupError(T("Administrator permission was refused, so these were not installed: ", "관리자 권한을 허용하지 않아 설치하지 못했습니다: ") + names); }
        Log("elevated exit code " + code);
        if (code != 0) throw Failed(names, code);
    }

    public static int Elevated(string ids, string folder)
    {
        if (!new WindowsPrincipal(WindowsIdentity.GetCurrent()).IsInRole(WindowsBuiltInRole.Administrator)) return 5;
        foreach (var id in ids.Split(','))
        {
            var p = Packages.FirstOrDefault(x => x.Id == id && x.Admin);
            if (p == null) return 87;
            int code;
            try { code = Execute(p, folder); } catch (IOException) { return 2; }
            if (!Fine(code)) return code;
        }
        return 0;
    }

    void FetchApp(string folder)
    {
        if (Directory.Exists(Path.Combine(folder, ".git")))
        {
            say(T("This is a git checkout: its files stay as they are (update with git pull).", "git으로 받은 폴더라 파일은 그대로 둡니다(업데이트는 git pull)."));
            return;
        }
        var zip = Path.Combine(Cache, "app.zip");
        var unpacked = Path.Combine(Cache, "app");
        Download(Repository + "/archive/refs/heads/" + options.Branch + ".zip", zip, "HandMotion Studio");
        if (Directory.Exists(unpacked)) Directory.Delete(unpacked, true);
        say(T("Copying the app...", "앱 파일 복사 중..."));
        ZipFile.ExtractToDirectory(zip, unpacked);
        var top = Directory.GetDirectories(unpacked).Single();
        if (!IsApp(top)) throw new SetupError(T("The downloaded app is incomplete.", "받은 앱 파일이 올바르지 않습니다."));
        foreach (var file in Directory.GetFiles(top, "*", SearchOption.AllDirectories))
        {
            Check();
            var target = Path.Combine(folder, file.Substring(top.Length + 1));
            if (string.Equals(target, Application.ExecutablePath, StringComparison.OrdinalIgnoreCase)) continue;  // this program itself
            Directory.CreateDirectory(Path.GetDirectoryName(target));
            // cmd.exe loses its labels in scripts with bare line feeds
            if (file.EndsWith(".cmd")) File.WriteAllText(target, File.ReadAllText(file).Replace("\r\n", "\n").Replace("\n", "\r\n"), new UTF8Encoding(false));
            else File.Copy(file, target, true);
        }
        Directory.Delete(unpacked, true);
        File.Delete(zip);
    }

    void Prepare(string folder)
    {
        if (!File.Exists(Path.Combine(folder, @".venv\Scripts\python.exe")))
        {
            say(T("Creating the Python environment...", "Python 환경 만드는 중..."));
            Follow(FindPython(), "-m venv .venv", folder);
        }
        say(T("Installing packages, models and the screen (several minutes)...", "패키지와 모델을 받고 화면을 만드는 중(몇 분 걸립니다)..."));
        Follow("cmd.exe", "/d /c .\\start.cmd setup", folder);
    }

    void Follow(string file, string arguments, string folder)
    {
        Check(); percent(-1);
        var info = new ProcessStartInfo(file, arguments) { WorkingDirectory = folder, UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true, RedirectStandardInput = true, StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8 };
        info.EnvironmentVariables["PYTHONUTF8"] = "1";
        info.EnvironmentVariables["NO_COLOR"] = "1";
        info.EnvironmentVariables["PIP_DISABLE_PIP_VERSION_CHECK"] = "1";
        info.EnvironmentVariables.Remove("NoDefaultCurrentDirectoryInExePath");
        using (var p = new Process { StartInfo = info })
        {
            DataReceivedEventHandler line = delegate(object s, DataReceivedEventArgs e) { if (!string.IsNullOrWhiteSpace(e.Data)) say("  " + e.Data.Trim()); };
            p.OutputDataReceived += line; p.ErrorDataReceived += line;
            p.Start(); running = p;
            p.StandardInput.Close();
            p.BeginOutputReadLine(); p.BeginErrorReadLine();
            p.WaitForExit();
            running = null;
            Check();
            if (p.ExitCode != 0) throw new SetupError(T("The app could not be prepared. Close HandMotion Studio if it is running, check the internet connection and try again.", "앱을 준비하지 못했습니다. HandMotion Studio가 켜져 있으면 끄고, 인터넷 연결을 확인한 뒤 다시 시도하세요."));
        }
    }

    static void Shortcut(string folder)
    {
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic link = shell.CreateShortcut(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "HandMotion Studio.lnk"));
        link.TargetPath = Path.Combine(folder, "start.cmd");
        link.WorkingDirectory = folder;
        link.IconLocation = Path.Combine(Environment.SystemDirectory, "imageres.dll") + ",18";
        link.Save();
    }
}

class Window : Form
{
    readonly Options options;
    readonly Label intro = new Label(), folderLabel = new Label(), status = new Label();
    readonly TextBox folder = new TextBox(), log = new TextBox();
    readonly CheckBox blender = new CheckBox(), shortcut = new CheckBox();
    readonly Button browse = new Button(), install = new Button(), close = new Button(), language = new Button();
    readonly ProgressBar bar = new ProgressBar();
    Installer installer;  // while it works
    bool done;

    static string T(string en, string ko) { return Program.T(en, ko); }

    public Window(Options options)
    {
        this.options = options;
        Font = new Font("Segoe UI", 9.5f);
        AutoScaleDimensions = new SizeF(96, 96); AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(620, 470); FormBorderStyle = FormBorderStyle.FixedSingle; MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen; BackColor = Color.White;
        var title = new Label { Text = "HandMotion Studio", Font = new Font("Segoe UI Semibold", 17f), Bounds = new Rectangle(20, 14, 440, 38) };
        language.SetBounds(500, 18, 100, 28);
        intro.SetBounds(22, 56, 578, 66);
        folderLabel.SetBounds(22, 126, 578, 20);
        folder.SetBounds(24, 148, 466, 26); folder.Text = options.Folder;
        browse.SetBounds(500, 146, 100, 28);
        blender.SetBounds(24, 184, 578, 24); blender.Checked = options.Blender;
        shortcut.SetBounds(24, 210, 578, 24); shortcut.Checked = options.Shortcut;
        status.SetBounds(22, 244, 578, 22); status.AutoEllipsis = true;
        bar.SetBounds(24, 268, 576, 16);
        log.SetBounds(24, 294, 576, 122); log.Multiline = true; log.ReadOnly = true; log.ScrollBars = ScrollBars.Vertical; log.BackColor = Color.FromArgb(246, 247, 249); log.Font = new Font("Consolas", 8.5f);
        install.SetBounds(390, 428, 110, 30); close.SetBounds(508, 428, 92, 30);
        Controls.AddRange(new Control[] { title, language, intro, folderLabel, folder, browse, blender, shortcut, status, bar, log, install, close });
        AcceptButton = install;
        language.Click += delegate { Program.Korean = !Program.Korean; Words(); };
        browse.Click += delegate
        {
            using (var pick = new FolderBrowserDialog { SelectedPath = Path.GetDirectoryName(folder.Text) })
                if (pick.ShowDialog(this) == DialogResult.OK) folder.Text = Path.Combine(pick.SelectedPath, "HandMotion-Studio");
        };
        install.Click += delegate { if (done) Launch(); else Begin(); };
        close.Click += delegate { Close(); };
        Words();
    }

    void Words()
    {
        Text = T("HandMotion Studio Setup", "HandMotion Studio 설치");
        language.Text = Program.Korean ? "English" : "한국어";
        intro.Text = T("Installs the app and what it needs: Python 3.13, Node.js, the Visual C++ runtime and, if you want, Blender. Programs you already have are kept. Everything comes from the official sites; about 1 GB is downloaded with Blender.",
            "앱과 필요한 프로그램(Python 3.13, Node.js, Visual C++ 런타임, 선택 시 Blender)을 설치합니다. 이미 있는 프로그램은 그대로 씁니다. 모두 공식 사이트에서 받으며, Blender를 포함하면 약 1GB를 내려받습니다.");
        folderLabel.Text = T("Install to", "설치할 폴더");
        browse.Text = T("Browse...", "찾아보기...");
        blender.Text = T("Blender (needed to save .blend and FBX files)", "Blender (.blend와 FBX로 저장할 때 필요)");
        shortcut.Text = T("Shortcut on the desktop", "바탕 화면에 바로 가기 만들기");
        install.Text = done ? T("Start the app", "앱 실행") : T("Install", "설치");
        close.Text = installer != null ? T("Cancel", "취소") : T("Close", "닫기");
    }

    void Enable(bool on) { foreach (Control c in new Control[] { folder, browse, blender, shortcut, install, language }) c.Enabled = on; }

    void Post(Action work) { try { BeginInvoke(work); } catch (InvalidOperationException) { } }

    void Begin()
    {
        options.Folder = folder.Text.Trim(); options.Blender = blender.Checked; options.Shortcut = shortcut.Checked;
        log.Clear(); Enable(false);
        installer = new Installer(options,
            delegate(string line) { Post(delegate { if (!line.StartsWith("  ")) status.Text = line; log.AppendText(line + Environment.NewLine); }); },
            delegate(int p) { Post(delegate { bar.Style = p < 0 ? ProgressBarStyle.Marquee : ProgressBarStyle.Continuous; if (p >= 0) bar.Value = p; }); });
        Words();
        var work = installer;
        new Thread(delegate()
        {
            string wrong = null;
            try { work.Run(); }
            catch (OperationCanceledException) { wrong = T("Cancelled. Run it again to continue.", "취소했습니다. 다시 실행하면 이어서 설치합니다."); }
            catch (Exception e) { wrong = e.Message; }
            Post(delegate { Finish(wrong); });
        }) { IsBackground = true }.Start();
    }

    void Finish(string wrong)
    {
        installer = null; done = wrong == null;
        bar.Style = ProgressBarStyle.Continuous; bar.Value = done ? 100 : 0;
        Enable(true); folder.Enabled = browse.Enabled = blender.Enabled = shortcut.Enabled = !done;
        Words();
        if (done) return;
        status.Text = wrong;
        log.AppendText(wrong + Environment.NewLine + T("Log: ", "기록: ") + Installer.LogFile + Environment.NewLine);
    }

    void Launch()
    {
        Process.Start(new ProcessStartInfo(Path.Combine(options.Folder, "start.cmd")) { WorkingDirectory = options.Folder, UseShellExecute = true });
        Close();
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (installer != null)
        {
            e.Cancel = true;
            if (MessageBox.Show(this, T("Stop the installation?", "설치를 중단할까요?"), Text, MessageBoxButtons.YesNo) == DialogResult.Yes && installer != null) installer.Cancel();
        }
        base.OnFormClosing(e);
    }
}
