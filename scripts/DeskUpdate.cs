// Separate Windows process: never replace Python/Qt while the old app owns its files.
// Compiled with the .NET Framework compiler included with Windows 10/11 x64.
using System;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

internal static class DeskUpdate
{
    static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    static readonly string Cache = Path.Combine(Environment.GetFolderPath(
        Environment.SpecialFolder.LocalApplicationData), "ZapretDesk", "app-updates");
    static readonly string App = Path.Combine(Root, "ZapretDesk.exe");
    const string Options = "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /RESTARTEXITCODE=3010 /NOCLOSEAPPLICATIONS /NORESTARTAPPLICATIONS ";
    static string session, state, stage;

    static void Check(bool ok, string error)
    {
        if (!ok) throw new InvalidOperationException(error);
    }

    static void Log(string text)
    {
        try { File.AppendAllText(Path.Combine(Cache, "update.log"),
            DateTime.Now.ToString("s") + " " + text + Environment.NewLine); }
        catch (Exception) { }
    }

    static string Stage(string version, string digest, string role)
    {
        Check(Regex.IsMatch(version, @"\A[0-9]+\.[0-9]+\.[0-9]+\z"), "Invalid version");
        string file = "ZapretDesk-Setup-" + version + "-x64.exe";
        string target = Path.Combine(stage, role + "-" + file);
        using (var source = File.OpenRead(Path.Combine(Cache, file)))
        using (var copy = new FileStream(target, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None))
        using (var hash = SHA256.Create())
        {
            source.CopyTo(copy);
            copy.Position = 0;
            string actual = BitConverter.ToString(hash.ComputeHash(copy)).Replace("-", "").ToLowerInvariant();
            Check(actual == digest, "SHA-256: " + file);
        }
        return target;
    }

    static Process Start(string path, string arguments)
    {
        return Process.Start(new ProcessStartInfo(path, arguments) {
            UseShellExecute = false, WorkingDirectory = Root
        });
    }

    // Keep an installer that needs a system restart separate from a failed launch.
    static int Install(string path)
    {
        using (var setup = Start(path, Options + "/DIR=\"" + Root.TrimEnd('\\') + "\""))
        {
            setup.WaitForExit();
            Log("Setup " + Path.GetFileName(path) + ": " + setup.ExitCode);
            return setup.ExitCode;
        }
    }

    static bool Launch(string version, string outcome)
    {
        string id = Guid.NewGuid().ToString("N");
        using (var ready = new EventWaitHandle(false, EventResetMode.ManualReset,
                                               @"Local\ZapretDesk.Ready." + id))
        using (var child = Start(App, "--after-update " + id + " " + version + " " + outcome + " " + state))
        {
            for (int i = 0; i < 300; i++)
            {
                if (ready.WaitOne(200)) return true;
                if (child.HasExited) return false;
            }
            // Only our own unresponsive startup process, never an existing user instance.
            if (!child.HasExited && !ready.WaitOne(0)) child.Kill();
            else if (ready.WaitOne(0)) return true;
            child.WaitForExit();
            return false;
        }
    }

    static int Apply(string next, string previous, string newVersion, string oldVersion)
    {
        int result = -1;
        try
        {
            result = Install(next);
            if (result == 0 && Launch(newVersion, "updated")) return 0;
        }
        catch (Exception e) { Log(e.Message); }
        if (result != 3010)
        {
            Log("Restoring " + oldVersion);
            result = Install(previous);
            if (result == 0 && Launch(oldVersion, "restored")) return 2;
        }
        if (result == 3010)
        {
            MessageBox.Show("Для завершения установки перезагрузите Windows.", "Zapret Desk");
            return 3;
        }
        throw new InvalidOperationException("Не удалось вернуть предыдущую версию.");
    }

    [STAThread]
    static int Main(string[] args)
    {
        bool accepted = false;
        try
        {
            if (args.Length != 7) return 1;
            session = Guid.ParseExact(args[1], "N").ToString("N");
            state = args[6];
            Check(Regex.IsMatch(state, @"\A[0-9]{1,12},[0-9]{1,12},[01]\z"), "Invalid state");
            using (var parent = Process.GetProcessById(int.Parse(args[0])))
            using (var ready = EventWaitHandle.OpenExisting(@"Local\ZapretDesk.Prepared." + session))
            using (var commit = EventWaitHandle.OpenExisting(@"Local\ZapretDesk.Commit." + session))
            {
                Check(parent.MainModule.FileName.Equals(App, StringComparison.OrdinalIgnoreCase),
                      "Unexpected parent");
                string folder = Path.Combine(Root, ".update-" + session);
                Check(!Directory.Exists(folder), "Staging directory exists");
                Directory.CreateDirectory(folder);
                stage = folder;
                // Execute only copies checked against digests passed directly by the app.
                string previous = Stage(args[2], args[3], "rollback");
                string next = Stage(args[4], args[5], "update");
                ready.Set();
                if (!commit.WaitOne(60000)) return 1;
                accepted = true;
                Check(parent.WaitForExit(60000), "Не удалось дождаться закрытия Zapret Desk.");
                int code = Apply(next, previous, args[4], args[2]);
                Log("Update result: " + code);
                return code;
            }
        }
        catch (Exception e)
        {
            Log(e.Message);
            if (accepted)
                MessageBox.Show("Обновление не завершено. " + e.Message +
                    "\nПроверьте журнал и сохранённые установщики: " + Cache, "Zapret Desk");
            return 1;
        }
        finally
        {
            if (stage != null)
                try { Directory.Delete(stage, true); } catch (Exception e) { Log(e.Message); }
        }
    }
}
