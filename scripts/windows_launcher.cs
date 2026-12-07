using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class LectureFlowLauncher
{
    [STAThread]
    private static void Main()
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(root, ".venv", "Scripts", "pythonw.exe");
        string launcher = Path.Combine(root, "scripts", "desktop.py");
        if (!File.Exists(python) || !File.Exists(launcher))
        {
            MessageBox.Show("Keep LectureFlow.exe in the project directory, beside .venv and scripts.", "LectureFlow AI", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return;
        }
        try
        {
            ProcessStartInfo start = new ProcessStartInfo(python, "\"" + launcher + "\"");
            start.WorkingDirectory = root;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.EnvironmentVariables.Remove("SSLKEYLOGFILE");
            Process.Start(start);
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "LectureFlow AI", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
