using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

namespace RadSoonInstaller
{
    internal static class Tokens
    {
        public static readonly Color SurfaceBase = Color.FromArgb(0xFF, 0xFF, 0xFF);
        public static readonly Color SurfaceSubtle = Color.FromArgb(0xF8, 0xFA, 0xFD);
        public static readonly Color SurfaceHover = Color.FromArgb(0xF0, 0xF4, 0xF9);
        public static readonly Color SurfaceWell = Color.FromArgb(0xE9, 0xEE, 0xF6);
        public static readonly Color SurfaceInverse = Color.FromArgb(0x1F, 0x1F, 0x1F);
        public static readonly Color SurfaceInverseHover = Color.FromArgb(0x3C, 0x3C, 0x3C);

        public static readonly Color BorderDefault = Color.FromArgb(0xE1, 0xE3, 0xE1);
        public static readonly Color BorderStrong = Color.FromArgb(0xC4, 0xC7, 0xC5);

        public static readonly Color TextPrimary = Color.FromArgb(0x1F, 0x1F, 0x1F);
        public static readonly Color TextSecondary = Color.FromArgb(0x44, 0x47, 0x46);
        public static readonly Color TextTertiary = Color.FromArgb(0x6B, 0x6F, 0x6D);
        public static readonly Color TextInverse = Color.FromArgb(0xFF, 0xFF, 0xFF);

        public static readonly Color Accent = Color.FromArgb(0x0B, 0x57, 0xD0);
        public static readonly Color AccentSoft = Color.FromArgb(0xD3, 0xE3, 0xFD);
        public static readonly Color AccentBorder = Color.FromArgb(0x8A, 0xB4, 0xF8);

        public static readonly Color Success = Color.FromArgb(0x14, 0x6C, 0x2E);
        public static readonly Color SuccessSoft = Color.FromArgb(0xC4, 0xEE, 0xD0);
        public static readonly Color Warning = Color.FromArgb(0x8C, 0x4A, 0x00);
        public static readonly Color WarningSoft = Color.FromArgb(0xFF, 0xEF, 0xC9);
        public static readonly Color WarningBorder = Color.FromArgb(0xE8, 0xB9, 0x59);
        public static readonly Color Danger = Color.FromArgb(0xB3, 0x26, 0x1E);
        public static readonly Color DangerSoft = Color.FromArgb(0xF9, 0xDE, 0xDC);
        public static readonly Color DangerBorder = Color.FromArgb(0xE4, 0x9C, 0x98);
    }

    internal static class GdiHelper
    {
        public static GraphicsPath RoundedRect(RectangleF bounds, float radius)
        {
            GraphicsPath path = new GraphicsPath();
            float r = Math.Max(0f, Math.Min(radius, Math.Min(bounds.Width, bounds.Height) / 2f));
            if (r <= 0.1f)
            {
                path.AddRectangle(bounds);
                return path;
            }
            float d = r * 2f;
            path.AddArc(bounds.X, bounds.Y, d, d, 180, 90);
            path.AddArc(bounds.Right - d, bounds.Y, d, d, 270, 90);
            path.AddArc(bounds.Right - d, bounds.Bottom - d, d, d, 0, 90);
            path.AddArc(bounds.X, bounds.Bottom - d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }

        public static void FillRoundRect(Graphics g, Brush brush, RectangleF rect, float radius)
        {
            using (GraphicsPath p = RoundedRect(rect, radius))
            {
                g.FillPath(brush, p);
            }
        }

        public static void DrawRoundRect(Graphics g, Pen pen, RectangleF rect, float radius)
        {
            using (GraphicsPath p = RoundedRect(rect, radius))
            {
                g.DrawPath(pen, p);
            }
        }
    }

    internal enum PillVariant
    {
        Primary,
        Secondary,
        Ghost,
        Danger
    }

    internal sealed class RadPillButton : Control
    {
        private bool _hover;
        private bool _down;
        public PillVariant Variant { get; set; }
        public Color HostBackground { get; set; }

        public RadPillButton()
        {
            Variant = PillVariant.Secondary;
            HostBackground = Tokens.SurfaceBase;
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
            Cursor = Cursors.Hand;
            Font = new Font("Microsoft JhengHei UI", 9.5f, FontStyle.Regular);
            Size = new Size(92, 32);
        }

        protected override void OnMouseEnter(EventArgs e) { _hover = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { _hover = false; _down = false; Invalidate(); base.OnMouseLeave(e); }
        protected override void OnMouseDown(MouseEventArgs e) { if (e.Button == MouseButtons.Left) { _down = true; Invalidate(); } base.OnMouseDown(e); }
        protected override void OnMouseUp(MouseEventArgs e) { _down = false; Invalidate(); base.OnMouseUp(e); }

        public void PerformClick()
        {
            if (Enabled) OnClick(EventArgs.Empty);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.Clear(HostBackground);

            Color fill, outline, fg;
            if (!Enabled)
            {
                fill = Tokens.SurfaceWell;
                outline = Tokens.BorderDefault;
                fg = Color.FromArgb(0xA9, 0xAC, 0xAA);
            }
            else if (Variant == PillVariant.Primary)
            {
                fill = _hover ? Tokens.SurfaceInverseHover : Tokens.SurfaceInverse;
                outline = fill;
                fg = Tokens.TextInverse;
            }
            else if (Variant == PillVariant.Danger)
            {
                fill = _hover ? Tokens.DangerSoft : Tokens.SurfaceBase;
                outline = _hover ? Tokens.DangerBorder : Tokens.BorderDefault;
                fg = Tokens.Danger;
            }
            else if (Variant == PillVariant.Ghost)
            {
                fill = _hover ? Tokens.SurfaceHover : HostBackground;
                outline = fill;
                fg = Tokens.TextSecondary;
            }
            else
            {
                fill = _down ? Tokens.SurfaceWell : (_hover ? Tokens.SurfaceHover : Tokens.SurfaceBase);
                outline = _hover ? Tokens.BorderStrong : Tokens.BorderDefault;
                fg = Tokens.TextPrimary;
            }

            RectangleF rect = new RectangleF(0.5f, 0.5f, Width - 1.5f, Height - 1.5f);
            float radius = rect.Height / 2f;
            using (SolidBrush br = new SolidBrush(fill)) GdiHelper.FillRoundRect(g, br, rect, radius);
            if (Variant != PillVariant.Ghost || _hover)
            {
                using (Pen pen = new Pen(outline, 1f)) GdiHelper.DrawRoundRect(g, pen, rect, radius);
            }

            using (StringFormat sf = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center })
            using (SolidBrush tbr = new SolidBrush(fg))
            {
                Font f = (Variant == PillVariant.Primary) ? new Font(Font, FontStyle.Bold) : Font;
                g.DrawString(Text, f, tbr, new RectangleF(0, 0, Width, Height), sf);
                if (Variant == PillVariant.Primary) f.Dispose();
            }
        }
    }

    internal sealed class RadCheckRow : Control
    {
        private bool _checked = true;
        private bool _hover;
        public event EventHandler CheckedChanged;

        public bool Checked
        {
            get { return _checked; }
            set { if (_checked != value) { _checked = value; Invalidate(); if (CheckedChanged != null) CheckedChanged(this, EventArgs.Empty); } }
        }

        public RadCheckRow()
        {
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
            Cursor = Cursors.Hand;
            Font = new Font("Microsoft JhengHei UI", 9.25f, FontStyle.Regular);
            Size = new Size(440, 34);
        }

        protected override void OnMouseEnter(EventArgs e) { _hover = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { _hover = false; Invalidate(); base.OnMouseLeave(e); }
        protected override void OnClick(EventArgs e) { Checked = !Checked; base.OnClick(e); }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.Clear(Tokens.SurfaceBase);

            Color fill = _checked ? Tokens.AccentSoft : (_hover ? Tokens.SurfaceHover : Tokens.SurfaceSubtle);
            Color outline = _checked ? Tokens.AccentBorder : (_hover ? Tokens.BorderStrong : Tokens.BorderDefault);

            RectangleF rect = new RectangleF(0.5f, 0.5f, Width - 1.5f, Height - 1.5f);
            using (SolidBrush br = new SolidBrush(fill)) GdiHelper.FillRoundRect(g, br, rect, 10f);
            using (Pen pen = new Pen(outline, 1f)) GdiHelper.DrawRoundRect(g, pen, rect, 10f);

            // 4px square checkbox per Rad Soon DESIGN.md
            float boxSz = 15f;
            float bx = 12f;
            float by = (Height - boxSz) / 2f;
            RectangleF boxRect = new RectangleF(bx, by, boxSz, boxSz);
            if (_checked)
            {
                using (SolidBrush abr = new SolidBrush(Tokens.Accent)) GdiHelper.FillRoundRect(g, abr, boxRect, 4f);
                using (Pen tp = new Pen(Color.White, 1.9f) { StartCap = LineCap.Round, EndCap = LineCap.Round, LineJoin = LineJoin.Round })
                {
                    g.DrawLines(tp, new PointF[] {
                        new PointF(bx + boxSz * 0.24f, by + boxSz * 0.52f),
                        new PointF(bx + boxSz * 0.44f, by + boxSz * 0.72f),
                        new PointF(bx + boxSz * 0.78f, by + boxSz * 0.30f)
                    });
                }
            }
            else
            {
                using (SolidBrush wbr = new SolidBrush(Tokens.SurfaceBase)) GdiHelper.FillRoundRect(g, wbr, boxRect, 4f);
                using (Pen bpen = new Pen(Tokens.BorderStrong, 1f)) GdiHelper.DrawRoundRect(g, bpen, boxRect, 4f);
            }

            using (StringFormat sf = new StringFormat { Alignment = StringAlignment.Near, LineAlignment = StringAlignment.Center })
            using (SolidBrush tbr = new SolidBrush(Tokens.TextPrimary))
            {
                g.DrawString(Text, Font, tbr, new RectangleF(bx + boxSz + 10f, 0, Width - (bx + boxSz + 20f), Height), sf);
            }
        }
    }

    internal sealed class RadStatusRow : Control
    {
        public string LabelText { get; set; }
        public string ValueText { get; set; }
        public string BadgeText { get; set; }
        public Color DotColor { get; set; }
        public Color BadgeBg { get; set; }
        public Color BadgeFg { get; set; }

        public RadStatusRow()
        {
            LabelText = "";
            ValueText = "";
            BadgeText = "";
            DotColor = Tokens.TextTertiary;
            BadgeBg = Tokens.SurfaceWell;
            BadgeFg = Tokens.TextSecondary;
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
            Size = new Size(440, 44);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.Clear(Tokens.SurfaceBase);

            float dy = Height / 2f;
            using (SolidBrush dbr = new SolidBrush(DotColor))
            {
                g.FillEllipse(dbr, 4f, dy - 4f, 8f, 8f);
            }

            using (Font fLbl = new Font("Microsoft JhengHei UI", 8.2f, FontStyle.Regular))
            using (Font fVal = new Font("Microsoft JhengHei UI", 9.0f, FontStyle.Regular))
            using (SolidBrush bLbl = new SolidBrush(Tokens.TextTertiary))
            using (SolidBrush bVal = new SolidBrush(Tokens.TextPrimary))
            {
                g.DrawString(LabelText, fLbl, bLbl, 20f, 5f);
                g.DrawString(ValueText, fVal, bVal, 20f, 21f);
            }

            if (!string.IsNullOrEmpty(BadgeText))
            {
                using (Font fBad = new Font("Microsoft JhengHei UI", 8.2f, FontStyle.Bold))
                using (SolidBrush bbg = new SolidBrush(BadgeBg))
                using (SolidBrush bfg = new SolidBrush(BadgeFg))
                {
                    SizeF sz = g.MeasureString(BadgeText, fBad);
                    float bw = sz.Width + 16f;
                    float bh = 22f;
                    RectangleF brect = new RectangleF(Width - bw - 2f, (Height - bh) / 2f, bw, bh);
                    GdiHelper.FillRoundRect(g, bbg, brect, bh / 2f);
                    using (StringFormat sf = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center })
                    {
                        g.DrawString(BadgeText, fBad, bfg, brect, sf);
                    }
                }
            }
        }
    }

    internal sealed class RadBannerBox : Control
    {
        public string TitleText { get; set; }
        public string BodyText { get; set; }

        public RadBannerBox()
        {
            TitleText = "";
            BodyText = "";
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
            Size = new Size(440, 48);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.Clear(Tokens.SurfaceBase);

            RectangleF rect = new RectangleF(0.5f, 0.5f, Width - 1.5f, Height - 1.5f);
            using (SolidBrush br = new SolidBrush(Tokens.WarningSoft)) GdiHelper.FillRoundRect(g, br, rect, 10f);
            using (Pen pen = new Pen(Tokens.WarningBorder, 1f)) GdiHelper.DrawRoundRect(g, pen, rect, 10f);

            // Warning triangle vector icon
            float cx = 19f, cy = Height / 2f;
            using (Pen wp = new Pen(Tokens.Warning, 1.6f) { LineJoin = LineJoin.Round })
            {
                g.DrawPolygon(wp, new PointF[] {
                    new PointF(cx, cy - 6.5f),
                    new PointF(cx + 7f, cy + 5.5f),
                    new PointF(cx - 7f, cy + 5.5f)
                });
                g.DrawLine(wp, cx, cy - 2.2f, cx, cy + 1.4f);
            }
            using (SolidBrush wbr = new SolidBrush(Tokens.Warning))
            {
                g.FillEllipse(wbr, cx - 1.1f, cy + 2.8f, 2.2f, 2.2f);
            }

            using (Font ft = new Font("Microsoft JhengHei UI", 8.8f, FontStyle.Bold))
            using (Font fb = new Font("Microsoft JhengHei UI", 8.2f, FontStyle.Regular))
            using (SolidBrush bt = new SolidBrush(Tokens.Warning))
            using (SolidBrush bb = new SolidBrush(Tokens.TextPrimary))
            {
                g.DrawString(TitleText, ft, bt, 34f, 6f);
                g.DrawString(BodyText, fb, bb, 34f, 24f);
            }
        }
    }

    internal sealed class InstallOptions
    {
        public string InstallDir = @"C:\Program Files\RadSoon-PacsRisGuard";
        public string JrePath = InstallerCore.DetectJava14Jre();
        public bool HasDirOverride = false;
        public bool HasJreOverride = false;
        public bool UpgradeMode = false;
        public bool InstallJreBridge = true;
        public bool CreateShortcuts = true;
        public bool AutoStart = true;
        public bool LaunchAfterInstall = true;
        public bool RegisterArp = true;
    }

    internal static class InstallerCore
    {
        private const string ArpRegPath = @"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\RadSoonPacsRisGuard";
        private const string RunRegPath = @"Software\Microsoft\Windows\CurrentVersion\Run";
        private const string RunRegName = "RadSoonPacsRisGuard";
        private const string AgentClass = "risbridge.RisBridgeAgent";

        public static void ApplySavedInstallLocations(InstallOptions opts)
        {
            if (opts == null) return;
            try
            {
                using (RegistryKey rk = Registry.LocalMachine.OpenSubKey(ArpRegPath))
                {
                    if (rk == null) return;
                    if (!opts.HasDirOverride)
                    {
                        string regDir = rk.GetValue("InstallLocation") as string;
                        if (!string.IsNullOrEmpty(regDir)) opts.InstallDir = regDir;
                    }
                    if (!opts.HasJreOverride)
                    {
                        string regJre = rk.GetValue("JrePath") as string;
                        if (!string.IsNullOrEmpty(regJre) && Directory.Exists(regJre)) opts.JrePath = regJre;
                    }
                }
            }
            catch { }
        }

        public static bool IsAlreadyInstalled(string dir)
        {
            return Directory.Exists(dir) && File.Exists(Path.Combine(dir, "PacsRisGuard.exe"));
        }

        private static bool HasValidJreExt(string dir)
        {
            return !string.IsNullOrEmpty(dir) && Directory.Exists(Path.Combine(dir, "lib", "ext"));
        }

        public static string DetectJava14Jre()
        {
            // 1. Check running legacy javaw.exe processes
            try
            {
                foreach (Process p in Process.GetProcessesByName("javaw"))
                {
                    try
                    {
                        string exe = p.MainModule != null ? p.MainModule.FileName : "";
                        if (!string.IsNullOrEmpty(exe)
                            && (exe.IndexOf("j2re1.4", StringComparison.OrdinalIgnoreCase) >= 0
                                || exe.IndexOf("1.4.2", StringComparison.OrdinalIgnoreCase) >= 0))
                        {
                            string binDir = Path.GetDirectoryName(exe);
                            string rootDir = binDir != null ? Path.GetDirectoryName(binDir) : null;
                            if (HasValidJreExt(rootDir)) return rootDir;
                        }
                    }
                    catch { }
                }
            }
            catch { }

            // 2. Default hospital path
            string defaultPath = @"C:\Program Files (x86)\Java\j2re1.4.2_19";
            if (HasValidJreExt(defaultPath)) return defaultPath;

            // 3. Scan common Java directories for j2re1.4* / jre1.4*
            string[] bases = new string[] {
                @"C:\Program Files (x86)\Java",
                @"C:\Program Files\Java",
                @"C:\Java"
            };
            foreach (string b in bases)
            {
                try
                {
                    if (!Directory.Exists(b)) continue;
                    foreach (string sub in Directory.GetDirectories(b))
                    {
                        string name = Path.GetFileName(sub) ?? "";
                        if ((name.StartsWith("j2re1.4", StringComparison.OrdinalIgnoreCase)
                             || name.StartsWith("jre1.4", StringComparison.OrdinalIgnoreCase))
                            && HasValidJreExt(sub))
                        {
                            return sub;
                        }
                    }
                }
                catch { }
            }

            // 4. Check 32-bit and 64-bit JavaSoft registry keys
            string[] regPaths = new string[] {
                @"SOFTWARE\WOW6432Node\JavaSoft\Java Runtime Environment",
                @"SOFTWARE\JavaSoft\Java Runtime Environment"
            };
            foreach (string rp in regPaths)
            {
                try
                {
                    using (RegistryKey rk = Registry.LocalMachine.OpenSubKey(rp))
                    {
                        if (rk == null) continue;
                        foreach (string subName in rk.GetSubKeyNames())
                        {
                            if (!subName.StartsWith("1.4", StringComparison.OrdinalIgnoreCase)) continue;
                            using (RegistryKey sub = rk.OpenSubKey(subName))
                            {
                                string jh = sub != null ? (sub.GetValue("JavaHome") as string) : null;
                                if (HasValidJreExt(jh)) return jh;
                            }
                        }
                    }
                }
                catch { }
            }

            return defaultPath;
        }

        public static bool IsJreBridgeInstalled(string jrePath)
        {
            if (!HasValidJreExt(jrePath)) return false;
            string jarDst = Path.Combine(jrePath, "lib", "ext", "RisBridgeAgent.jar");
            string propPath = Path.Combine(jrePath, "lib", "accessibility.properties");
            if (!File.Exists(jarDst) || !File.Exists(propPath)) return false;
            try
            {
                foreach (string ln in File.ReadAllLines(propPath, Encoding.Default))
                {
                    string t = ln.Trim();
                    if (t.StartsWith("assistive_technologies", StringComparison.OrdinalIgnoreCase)
                        && t.IndexOf(AgentClass, StringComparison.Ordinal) >= 0)
                    {
                        return true;
                    }
                }
            }
            catch { }
            return false;
        }

        public static bool IsLegacyJavaRisRunning()
        {
            try
            {
                Process[] procs = Process.GetProcessesByName("javaw");
                foreach (Process p in procs)
                {
                    try
                    {
                        string path = p.MainModule != null ? p.MainModule.FileName : "";
                        if (!string.IsNullOrEmpty(path)
                            && (path.IndexOf("j2re1.4", StringComparison.OrdinalIgnoreCase) >= 0
                                || path.IndexOf("1.4.2", StringComparison.OrdinalIgnoreCase) >= 0))
                        {
                            return true;
                        }
                    }
                    catch { }
                }
            }
            catch { }
            return false;
        }

        public static bool IsG3PacsPresent()
        {
            try
            {
                if (Process.GetProcessesByName("G3PACS").Length > 0) return true;
            }
            catch { }
            return Directory.Exists(@"C:\Program Files (x86)\INFINITT") || Directory.Exists(@"C:\INFINITT");
        }

        public static void StopRunningGuardProcesses()
        {
            try
            {
                foreach (Process p in Process.GetProcessesByName("PacsRisGuard"))
                {
                    try { p.Kill(); p.WaitForExit(2000); } catch { }
                }
            }
            catch { }

            try
            {
                ProcessStartInfo psi = new ProcessStartInfo(
                    "powershell",
                    "-NoProfile -Command \"Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*pacs_ris_guard.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }\""
                );
                psi.CreateNoWindow = true;
                psi.UseShellExecute = false;
                Process ps = Process.Start(psi);
                if (ps != null) ps.WaitForExit(3500);
            }
            catch { }
        }

        public static void RunInstall(InstallOptions opts, Action<int, string> report)
        {
            report(10, "正在停止執行中的舊版監控程序...");
            StopRunningGuardProcesses();

            report(25, "正在解壓縮應用程式與設計資源...");
            Directory.CreateDirectory(opts.InstallDir);
            Assembly asm = Assembly.GetExecutingAssembly();
            string resName = FindResourceName(asm, "payload.zip");
            if (resName == null) throw new InvalidOperationException("找不到內嵌安裝封包 payload.zip");

            string tempZip = Path.Combine(Path.GetTempPath(), "radsoon_payload_" + Guid.NewGuid().ToString("N") + ".zip");
            try
            {
                using (Stream s = asm.GetManifestResourceStream(resName))
                using (FileStream fs = new FileStream(tempZip, FileMode.Create, FileAccess.Write))
                {
                    s.CopyTo(fs);
                }
                using (ZipArchive arc = ZipFile.OpenRead(tempZip))
                {
                    foreach (ZipArchiveEntry entry in arc.Entries)
                    {
                        if (string.IsNullOrEmpty(entry.Name)) continue;
                        string dest = Path.Combine(opts.InstallDir, entry.FullName.Replace('/', Path.DirectorySeparatorChar));
                        Directory.CreateDirectory(Path.GetDirectoryName(dest));
                        entry.ExtractToFile(dest, true);
                    }
                }
            }
            finally
            {
                try { if (File.Exists(tempZip)) File.Delete(tempZip); } catch { }
            }

            report(45, "正在寫入解除安裝程式...");
            string selfExe = Assembly.GetExecutingAssembly().Location;
            string uninstExe = Path.Combine(opts.InstallDir, "Uninstall.exe");
            if (!string.Equals(Path.GetFullPath(selfExe), Path.GetFullPath(uninstExe), StringComparison.OrdinalIgnoreCase))
            {
                File.Copy(selfExe, uninstExe, true);
            }

            if (opts.InstallJreBridge && !string.IsNullOrEmpty(opts.JrePath) && Directory.Exists(opts.JrePath))
            {
                report(62, "正在安裝 Java 1.4.2 RIS 橋接模組 (不影響 jre6)...");
                InstallJreBridge(opts.JrePath, Path.Combine(opts.InstallDir, "RisBridgeAgent.jar"));
            }
            else
            {
                report(62, "略過 Java 1.4.2 JRE 橋接安裝");
            }

            string mainExe = Path.Combine(opts.InstallDir, "PacsRisGuard.exe");
            string icoPath = Path.Combine(opts.InstallDir, "assets", "app.ico");

            if (opts.CreateShortcuts)
            {
                report(78, "正在建立桌面與開始功能表捷徑...");
                CreateShortcuts(opts.InstallDir, mainExe, uninstExe, File.Exists(icoPath) ? icoPath : mainExe);
            }

            if (opts.AutoStart)
            {
                report(86, "正在設定開機自動啟動（所有使用者）...");
                using (RegistryKey rk = Registry.LocalMachine.CreateSubKey(RunRegPath))
                {
                    if (rk != null) rk.SetValue(RunRegName, "\"" + mainExe + "\"");
                }
                try
                {
                    using (RegistryKey rkUser = Registry.CurrentUser.OpenSubKey(RunRegPath, true))
                    {
                        if (rkUser != null) rkUser.DeleteValue(RunRegName, false);
                    }
                }
                catch { }
            }
            else if (opts.RegisterArp)
            {
                try
                {
                    using (RegistryKey rk = Registry.LocalMachine.OpenSubKey(RunRegPath, true))
                    {
                        if (rk != null) rk.DeleteValue(RunRegName, false);
                    }
                }
                catch { }
                try
                {
                    using (RegistryKey rkUser = Registry.CurrentUser.OpenSubKey(RunRegPath, true))
                    {
                        if (rkUser != null) rkUser.DeleteValue(RunRegName, false);
                    }
                }
                catch { }
            }

            if (opts.RegisterArp)
            {
                report(92, "正在登錄 Windows 應用程式資訊...");
                using (RegistryKey rk = Registry.LocalMachine.CreateSubKey(ArpRegPath))
                {
                    if (rk != null)
                    {
                        rk.SetValue("DisplayName", "Rad Soon PACS-RIS Guard");
                        rk.SetValue("DisplayVersion", "3.2.0");
                        rk.SetValue("Publisher", "Rad Soon");
                        rk.SetValue("InstallLocation", opts.InstallDir);
                        rk.SetValue("JrePath", opts.JrePath ?? "");
                        rk.SetValue("DisplayIcon", File.Exists(icoPath) ? icoPath : mainExe);
                        rk.SetValue("UninstallString", "\"" + uninstExe + "\" /uninstall");
                        rk.SetValue("NoModify", 1, RegistryValueKind.DWord);
                        rk.SetValue("NoRepair", 1, RegistryValueKind.DWord);
                    }
                }
            }

            if (opts.LaunchAfterInstall && File.Exists(mainExe))
            {
                report(98, "正在啟動 PACS-RIS Guard...");
                Process.Start(new ProcessStartInfo(mainExe) { WorkingDirectory = opts.InstallDir, UseShellExecute = true });
            }
            report(100, "安裝完成！");
        }

        public static void RunUninstall(InstallOptions opts, Action<int, string> report)
        {
            report(15, "正在停止執行中的 PACS-RIS Guard...");
            StopRunningGuardProcesses();

            string jre = opts.JrePath;
            if (!opts.HasJreOverride)
            {
                try
                {
                    using (RegistryKey rk = Registry.LocalMachine.OpenSubKey(ArpRegPath))
                    {
                        if (rk != null)
                        {
                            string regJre = rk.GetValue("JrePath") as string;
                            if (!string.IsNullOrEmpty(regJre)) jre = regJre;
                        }
                    }
                }
                catch { }
            }

            if (!string.IsNullOrEmpty(jre) && Directory.Exists(jre))
            {
                report(40, "正在移除 Java 1.4.2 RIS 橋接模組...");
                UninstallJreBridge(jre);
            }

            if (opts.CreateShortcuts)
            {
                report(60, "正在移除桌面與開始功能表捷徑...");
                RemoveShortcuts();
            }

            if (opts.AutoStart)
            {
                report(75, "正在清除開機自動啟動與登錄資訊...");
                try
                {
                    using (RegistryKey rk = Registry.LocalMachine.OpenSubKey(RunRegPath, true))
                    {
                        if (rk != null) rk.DeleteValue(RunRegName, false);
                    }
                }
                catch { }
                try
                {
                    using (RegistryKey rk = Registry.CurrentUser.OpenSubKey(RunRegPath, true))
                    {
                        if (rk != null) rk.DeleteValue(RunRegName, false);
                    }
                }
                catch { }
            }

            if (opts.RegisterArp)
            {
                try { Registry.LocalMachine.DeleteSubKeyTree(ArpRegPath, false); } catch { }
                try
                {
                    string tmpState = Path.Combine(Path.GetTempPath(), "infinitt_ris_bridge.json");
                    if (File.Exists(tmpState)) File.Delete(tmpState);
                }
                catch { }
            }

            report(90, "正在刪除安裝目錄檔案...");
            string selfExe = Path.GetFullPath(Assembly.GetExecutingAssembly().Location);
            string targetDir = Path.GetFullPath(opts.InstallDir);
            if (Directory.Exists(targetDir))
            {
                bool runningInsideTarget = selfExe.StartsWith(targetDir, StringComparison.OrdinalIgnoreCase);
                if (!runningInsideTarget)
                {
                    Directory.Delete(targetDir, true);
                }
                else
                {
                    foreach (string f in Directory.GetFiles(targetDir, "*", SearchOption.AllDirectories))
                    {
                        if (!string.Equals(Path.GetFullPath(f), selfExe, StringComparison.OrdinalIgnoreCase))
                        {
                            try { File.Delete(f); } catch { }
                        }
                    }
                    try
                    {
                        Process.Start(new ProcessStartInfo("cmd.exe", "/c ping 127.0.0.1 -n 3 >nul & rmdir /s /q \"" + targetDir + "\"")
                        {
                            CreateNoWindow = true,
                            WindowStyle = ProcessWindowStyle.Hidden,
                            UseShellExecute = false
                        });
                    }
                    catch { }
                }
            }
            report(100, "已完整解除安裝！");
        }

        private static string ComputeSha256(string filePath)
        {
            using (SHA256 sha = SHA256.Create())
            using (FileStream fs = File.OpenRead(filePath))
            {
                byte[] hash = sha.ComputeHash(fs);
                return BitConverter.ToString(hash).Replace("-", "");
            }
        }

        private static void InstallJreBridge(string jrePath, string jarSrc)
        {
            if (!File.Exists(jarSrc)) throw new FileNotFoundException("找不到 RisBridgeAgent.jar", jarSrc);
            string extDir = Path.Combine(jrePath, "lib", "ext");
            Directory.CreateDirectory(extDir);
            string jarDst = Path.Combine(extDir, "RisBridgeAgent.jar");

            bool needCopy = true;
            if (File.Exists(jarDst))
            {
                try
                {
                    if (ComputeSha256(jarSrc) == ComputeSha256(jarDst)) needCopy = false;
                }
                catch { }
            }
            if (needCopy)
            {
                try
                {
                    File.Copy(jarSrc, jarDst, true);
                }
                catch (IOException ioEx)
                {
                    throw new InvalidOperationException(
                        "無法覆寫 Java 1.4.2 橋接檔（可能被執行中的 Java 報告系統鎖定）。請先關閉 Java 報告系統 (RIS) 後再重試安裝。\n詳細：" + ioEx.Message,
                        ioEx
                    );
                }
            }

            string propPath = Path.Combine(jrePath, "lib", "accessibility.properties");
            string bakPath = propPath + ".bak";
            List<string> lines = new List<string>();
            if (File.Exists(propPath))
            {
                if (!File.Exists(bakPath)) File.Copy(propPath, bakPath, true);
                lines.AddRange(File.ReadAllLines(propPath, Encoding.Default));
            }

            List<string> outLines = new List<string>();
            bool found = false;
            foreach (string ln in lines)
            {
                string trim = ln.Trim();
                if (trim.StartsWith("assistive_technologies", StringComparison.OrdinalIgnoreCase) && trim.Contains("="))
                {
                    int eq = ln.IndexOf('=');
                    string rhs = eq >= 0 ? ln.Substring(eq + 1).Trim() : "";
                    List<string> items = new List<string>();
                    foreach (string part in rhs.Split(','))
                    {
                        string p = part.Trim();
                        if (p.Length > 0 && !items.Contains(p)) items.Add(p);
                    }
                    if (!items.Contains(AgentClass)) items.Add(AgentClass);
                    outLines.Add("assistive_technologies=" + string.Join(",", items.ToArray()));
                    found = true;
                }
                else
                {
                    outLines.Add(ln);
                }
            }
            if (!found) outLines.Add("assistive_technologies=" + AgentClass);
            File.WriteAllLines(propPath, outLines.ToArray(), Encoding.ASCII);
        }

        private static void UninstallJreBridge(string jrePath)
        {
            string jarDst = Path.Combine(jrePath, "lib", "ext", "RisBridgeAgent.jar");
            try { if (File.Exists(jarDst)) File.Delete(jarDst); } catch { }

            string propPath = Path.Combine(jrePath, "lib", "accessibility.properties");
            string bakPath = propPath + ".bak";
            if (File.Exists(bakPath))
            {
                File.Copy(bakPath, propPath, true);
                File.Delete(bakPath);
                return;
            }
            if (File.Exists(propPath))
            {
                List<string> kept = new List<string>();
                foreach (string ln in File.ReadAllLines(propPath, Encoding.Default))
                {
                    string trim = ln.Trim();
                    if (trim.StartsWith("assistive_technologies", StringComparison.OrdinalIgnoreCase) && trim.Contains("="))
                    {
                        int eq = ln.IndexOf('=');
                        string rhs = eq >= 0 ? ln.Substring(eq + 1).Trim() : "";
                        List<string> items = new List<string>();
                        foreach (string part in rhs.Split(','))
                        {
                            string p = part.Trim();
                            if (p.Length > 0 && p != AgentClass) items.Add(p);
                        }
                        if (items.Count > 0) kept.Add("assistive_technologies=" + string.Join(",", items.ToArray()));
                    }
                    else if (trim.Length > 0)
                    {
                        kept.Add(ln);
                    }
                }
                if (kept.Count == 0) File.Delete(propPath);
                else File.WriteAllLines(propPath, kept.ToArray(), Encoding.ASCII);
            }
        }

        private static void CreateShortcuts(string installDir, string targetExe, string uninstExe, string iconPath)
        {
            try
            {
                string desktopLnk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonDesktopDirectory), "PACS-RIS Guard.lnk");
                WriteShortcut(desktopLnk, targetExe, installDir, iconPath, "INFINITT PACS-RIS 智慧防呆");

                string smFolder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonPrograms), "Rad Soon PACS-RIS Guard");
                Directory.CreateDirectory(smFolder);
                WriteShortcut(Path.Combine(smFolder, "PACS-RIS Guard.lnk"), targetExe, installDir, iconPath, "啟動 PACS-RIS Guard");
                WriteShortcut(Path.Combine(smFolder, "解除安裝 PACS-RIS Guard.lnk"), uninstExe, installDir, iconPath, "解除安裝", "/uninstall");
            }
            catch { }
        }

        private static void RemoveShortcuts()
        {
            try
            {
                string desktopLnk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonDesktopDirectory), "PACS-RIS Guard.lnk");
                if (File.Exists(desktopLnk)) File.Delete(desktopLnk);

                string smFolder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonPrograms), "Rad Soon PACS-RIS Guard");
                if (Directory.Exists(smFolder)) Directory.Delete(smFolder, true);
            }
            catch { }
        }

        private static void WriteShortcut(string lnkPath, string target, string workDir, string iconPath, string desc, string args = "")
        {
            Type shellType = Type.GetTypeFromProgID("WScript.Shell");
            if (shellType == null) return;
            object shell = Activator.CreateInstance(shellType);
            object sc = shellType.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { lnkPath });
            Type scType = sc.GetType();
            scType.InvokeMember("TargetPath", BindingFlags.SetProperty, null, sc, new object[] { target });
            scType.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, sc, new object[] { workDir });
            scType.InvokeMember("IconLocation", BindingFlags.SetProperty, null, sc, new object[] { iconPath + ",0" });
            scType.InvokeMember("Description", BindingFlags.SetProperty, null, sc, new object[] { desc });
            if (!string.IsNullOrEmpty(args))
                scType.InvokeMember("Arguments", BindingFlags.SetProperty, null, sc, new object[] { args });
            scType.InvokeMember("Save", BindingFlags.InvokeMethod, null, sc, null);
        }

        public static string FindResourceName(Assembly asm, string suffix)
        {
            foreach (string name in asm.GetManifestResourceNames())
            {
                if (name.EndsWith(suffix, StringComparison.OrdinalIgnoreCase)) return name;
            }
            return null;
        }
    }

    internal sealed class SetupForm : Form
    {
        private readonly InstallOptions _opts;
        private readonly bool _uninstallMode;
        private RadStatusRow _rowJre;
        private RadStatusRow _rowPacs;
        private RadStatusRow _rowState;
        private RadBannerBox _bannerRis;
        private TextBox _txtDir;
        private RadCheckRow _chkJre;
        private RadCheckRow _chkShortcuts;
        private RadCheckRow _chkAutoStart;
        private RadCheckRow _chkLaunch;
        private ProgressBar _progress;
        private Label _lblStep;
        private RadPillButton _btnUninstall;
        private RadPillButton _btnCancel;
        private RadPillButton _btnPrimary;
        private Panel _footer;

        public SetupForm(InstallOptions opts, bool uninstallMode)
        {
            _opts = opts;
            _uninstallMode = uninstallMode;

            Text = "PACS-RIS Guard 安裝程式 — Rad Soon";
            BackColor = Tokens.SurfaceBase;
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(476, 560);
            AutoScaleMode = AutoScaleMode.Dpi;
            Font = new Font("Microsoft JhengHei UI", 9.5f, FontStyle.Regular);

            try { Icon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location); } catch { }

            BuildUi();
            RefreshEnv();
            if (_opts.UpgradeMode && !_uninstallMode)
            {
                Shown += delegate
                {
                    BeginInvoke((MethodInvoker)delegate
                    {
                        if (!IsDisposed) StartAction(false);
                    });
                };
            }
        }

        private void BuildUi()
        {
            int pad = 18;
            int w = ClientSize.Width - pad * 2;
            int y = 16;

            // Header
            Assembly asm = Assembly.GetExecutingAssembly();
            string iconRes = InstallerCore.FindResourceName(asm, "icon48.png");
            int textX = pad;
            if (iconRes != null)
            {
                using (Stream s = asm.GetManifestResourceStream(iconRes))
                {
                    PictureBox pb = new PictureBox
                    {
                        Image = Image.FromStream(s),
                        SizeMode = PictureBoxSizeMode.Zoom,
                        Location = new Point(pad, y + 2),
                        Size = new Size(28, 28),
                        BackColor = Tokens.SurfaceBase
                    };
                    Controls.Add(pb);
                    textX = pad + 38;
                }
            }

            Label lblTitle = new Label
            {
                Text = _uninstallMode ? "解除安裝 PACS-RIS Guard" : "PACS-RIS Guard 安裝程式",
                Font = new Font("Microsoft JhengHei UI", 13.5f, FontStyle.Bold),
                ForeColor = Tokens.TextPrimary,
                AutoSize = true,
                Location = new Point(textX, y)
            };
            Controls.Add(lblTitle);

            Label lblSub = new Label
            {
                Text = "INFINITT G3 PACS × Java 1.4.2 RIS 智慧防呆  ·  v3.2.0",
                Font = new Font("Microsoft JhengHei UI", 8.5f, FontStyle.Regular),
                ForeColor = Tokens.TextTertiary,
                AutoSize = true,
                Location = new Point(textX + 1, y + 27)
            };
            Controls.Add(lblSub);
            y += 56;

            AddDivider(pad, y, w);
            y += 4;

            _rowJre = new RadStatusRow { Location = new Point(pad, y), Size = new Size(w - 64, 44), LabelText = "Java 1.4.2 JRE (Pohai RIS)" };
            Controls.Add(_rowJre);

            RadPillButton btnBrowseJre = new RadPillButton { Text = "變更...", Variant = PillVariant.Ghost, Location = new Point(pad + w - 60, y + 8), Size = new Size(60, 26), Font = new Font("Microsoft JhengHei UI", 8.5f) };
            btnBrowseJre.Click += delegate { BrowseJre(); };
            Controls.Add(btnBrowseJre);
            y += 46;

            AddDivider(pad, y, w);
            y += 4;

            _rowPacs = new RadStatusRow { Location = new Point(pad, y), Size = new Size(w, 44), LabelText = "INFINITT G3 PACS" };
            Controls.Add(_rowPacs);
            y += 46;

            AddDivider(pad, y, w);
            y += 4;

            _rowState = new RadStatusRow { Location = new Point(pad, y), Size = new Size(w, 44), LabelText = "安裝狀態" };
            Controls.Add(_rowState);
            y += 48;

            AddDivider(pad, y, w);
            y += 12;

            // Optional RIS running warning banner
            _bannerRis = new RadBannerBox
            {
                Location = new Point(pad, y),
                Size = new Size(w, 46),
                TitleText = "偵測到 Java 報告系統正在執行中",
                BodyText = "安裝完成後請重新啟動一次 RIS，新模組才會生效",
                Visible = false
            };
            Controls.Add(_bannerRis);

            if (InstallerCore.IsLegacyJavaRisRunning())
            {
                _bannerRis.Visible = true;
                y += 56;
            }

            // Install path field
            Label lblDir = new Label
            {
                Text = "安裝路徑",
                Font = new Font("Microsoft JhengHei UI", 8.8f, FontStyle.Bold),
                ForeColor = Tokens.TextSecondary,
                AutoSize = true,
                Location = new Point(pad, y)
            };
            Controls.Add(lblDir);
            y += 22;

            Panel dirBox = new Panel
            {
                Location = new Point(pad, y),
                Size = new Size(w - 78, 30),
                BackColor = Tokens.SurfaceSubtle
            };
            dirBox.Paint += delegate(object s, PaintEventArgs pe)
            {
                pe.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
                using (Pen p = new Pen(Tokens.BorderDefault, 1f)) GdiHelper.DrawRoundRect(pe.Graphics, p, new RectangleF(0.5f, 0.5f, dirBox.Width - 1.5f, dirBox.Height - 1.5f), 8f);
            };
            _txtDir = new TextBox
            {
                BorderStyle = BorderStyle.None,
                BackColor = Tokens.SurfaceSubtle,
                ForeColor = Tokens.TextPrimary,
                Font = new Font("Consolas", 9f),
                Location = new Point(10, 7),
                Width = dirBox.Width - 20,
                Text = _opts.InstallDir
            };
            _txtDir.TextChanged += delegate { _opts.InstallDir = _txtDir.Text.Trim(); RefreshInstallStateRow(); };
            dirBox.Controls.Add(_txtDir);
            Controls.Add(dirBox);

            RadPillButton btnBrowseDir = new RadPillButton { Text = "瀏覽...", Variant = PillVariant.Secondary, Location = new Point(pad + w - 70, y), Size = new Size(70, 30), Font = new Font("Microsoft JhengHei UI", 8.8f) };
            btnBrowseDir.Click += delegate { BrowseInstallDir(); };
            Controls.Add(btnBrowseDir);
            y += 40;

            // Options
            Label lblOpts = new Label
            {
                Text = "安裝項目",
                Font = new Font("Microsoft JhengHei UI", 8.8f, FontStyle.Bold),
                ForeColor = Tokens.TextSecondary,
                AutoSize = true,
                Location = new Point(pad, y)
            };
            Controls.Add(lblOpts);
            y += 22;

            _chkJre = new RadCheckRow { Location = new Point(pad, y), Size = new Size(w, 34), Text = "安裝 Java 1.4.2 RIS 橋接與送出攔截模組（不影響 jre6）", Checked = _opts.InstallJreBridge };
            _chkJre.CheckedChanged += delegate { _opts.InstallJreBridge = _chkJre.Checked; };
            Controls.Add(_chkJre);
            y += 40;

            _chkShortcuts = new RadCheckRow { Location = new Point(pad, y), Size = new Size(w, 34), Text = "建立桌面與開始功能表捷徑", Checked = _opts.CreateShortcuts };
            _chkShortcuts.CheckedChanged += delegate { _opts.CreateShortcuts = _chkShortcuts.Checked; };
            Controls.Add(_chkShortcuts);
            y += 40;

            _chkAutoStart = new RadCheckRow { Location = new Point(pad, y), Size = new Size(w, 34), Text = "Windows 開機自動啟動背景監控", Checked = _opts.AutoStart };
            _chkAutoStart.CheckedChanged += delegate { _opts.AutoStart = _chkAutoStart.Checked; };
            Controls.Add(_chkAutoStart);
            y += 40;

            _chkLaunch = new RadCheckRow { Location = new Point(pad, y), Size = new Size(w, 34), Text = "安裝完成後立即啟動 PACS-RIS Guard", Checked = _opts.LaunchAfterInstall };
            _chkLaunch.CheckedChanged += delegate { _opts.LaunchAfterInstall = _chkLaunch.Checked; };
            Controls.Add(_chkLaunch);
            y += 44;

            // Progress + status caption
            _lblStep = new Label
            {
                Text = _uninstallMode ? "點擊「確認解除安裝」將還原 Java RIS 設定並移除程式" : "準備就緒，點擊「立即安裝」開始部署",
                Font = new Font("Microsoft JhengHei UI", 8.5f),
                ForeColor = Tokens.TextTertiary,
                AutoSize = false,
                Size = new Size(w, 20),
                Location = new Point(pad, y)
            };
            Controls.Add(_lblStep);
            y += 22;

            _progress = new ProgressBar { Location = new Point(pad, y), Size = new Size(w, 8), Minimum = 0, Maximum = 100, Value = 0, Style = ProgressBarStyle.Continuous };
            Controls.Add(_progress);
            y += 20;

            // Resize client height snugly before footer
            int footerH = 58;
            ClientSize = new Size(ClientSize.Width, y + footerH);

            Panel footerDiv = new Panel { BackColor = Tokens.BorderDefault, Location = new Point(0, y), Size = new Size(ClientSize.Width, 1) };
            Controls.Add(footerDiv);

            _footer = new Panel { BackColor = Tokens.SurfaceSubtle, Location = new Point(0, y + 1), Size = new Size(ClientSize.Width, footerH - 1) };
            Controls.Add(_footer);

            _btnUninstall = new RadPillButton
            {
                Text = "解除安裝",
                Variant = PillVariant.Danger,
                HostBackground = Tokens.SurfaceSubtle,
                Location = new Point(pad, 13),
                Size = new Size(88, 32)
            };
            _btnUninstall.Click += delegate { StartAction(true); };
            _footer.Controls.Add(_btnUninstall);

            _btnPrimary = new RadPillButton
            {
                Text = _uninstallMode ? "確認解除安裝" : "立即安裝",
                Variant = _uninstallMode ? PillVariant.Danger : PillVariant.Primary,
                HostBackground = Tokens.SurfaceSubtle,
                Location = new Point(ClientSize.Width - pad - 114, 13),
                Size = new Size(114, 32)
            };
            _btnPrimary.Click += delegate { StartAction(_uninstallMode); };
            _footer.Controls.Add(_btnPrimary);

            _btnCancel = new RadPillButton
            {
                Text = "取消",
                Variant = PillVariant.Secondary,
                HostBackground = Tokens.SurfaceSubtle,
                Location = new Point(ClientSize.Width - pad - 114 - 8 - 76, 13),
                Size = new Size(76, 32)
            };
            _btnCancel.Click += delegate { Close(); };
            _footer.Controls.Add(_btnCancel);
        }

        private void AddDivider(int x, int y, int w)
        {
            Controls.Add(new Panel { BackColor = Tokens.BorderDefault, Location = new Point(x, y), Size = new Size(w, 1) });
        }

        private void BrowseJre()
        {
            using (FolderBrowserDialog fbd = new FolderBrowserDialog { Description = "選擇 Java 1.4.2 JRE 資料夾（包含 lib\\ext）", SelectedPath = Directory.Exists(_opts.JrePath) ? _opts.JrePath : @"C:\Program Files (x86)\Java" })
            {
                if (fbd.ShowDialog(this) == DialogResult.OK)
                {
                    _opts.JrePath = fbd.SelectedPath;
                    _opts.HasJreOverride = true;
                    RefreshEnv();
                }
            }
        }

        private void BrowseInstallDir()
        {
            using (FolderBrowserDialog fbd = new FolderBrowserDialog { Description = "選擇安裝目錄", SelectedPath = _opts.InstallDir })
            {
                if (fbd.ShowDialog(this) == DialogResult.OK)
                {
                    _txtDir.Text = fbd.SelectedPath;
                    _opts.HasDirOverride = true;
                }
            }
        }

        private void RefreshEnv()
        {
            bool jreOk = !string.IsNullOrEmpty(_opts.JrePath) && Directory.Exists(Path.Combine(_opts.JrePath, "lib", "ext"));
            if (jreOk)
            {
                bool bridgeInstalled = InstallerCore.IsJreBridgeInstalled(_opts.JrePath);
                _rowJre.DotColor = Tokens.Success;
                _rowJre.ValueText = _opts.JrePath;
                if (bridgeInstalled)
                {
                    _rowJre.BadgeText = "已安裝橋接";
                    _rowJre.BadgeBg = Tokens.SuccessSoft;
                    _rowJre.BadgeFg = Tokens.Success;
                }
                else
                {
                    _rowJre.BadgeText = "將套用修正";
                    _rowJre.BadgeBg = Tokens.AccentSoft;
                    _rowJre.BadgeFg = Tokens.Accent;
                }
            }
            else
            {
                _rowJre.DotColor = Tokens.Warning;
                _rowJre.ValueText = string.IsNullOrEmpty(_opts.JrePath) ? "未自動偵測到 Java 1.4.2" : _opts.JrePath;
                _rowJre.BadgeText = "請指定路徑";
                _rowJre.BadgeBg = Tokens.WarningSoft;
                _rowJre.BadgeFg = Tokens.Warning;
            }
            _rowJre.Invalidate();

            bool pacsOk = InstallerCore.IsG3PacsPresent();
            _rowPacs.DotColor = pacsOk ? Tokens.Success : Tokens.TextTertiary;
            _rowPacs.ValueText = pacsOk ? "已偵測 INFINITT G3 PACS 環境" : "尚未啟動（執行後自動連線）";
            _rowPacs.BadgeText = pacsOk ? "就緒" : "待機";
            _rowPacs.BadgeBg = pacsOk ? Tokens.AccentSoft : Tokens.SurfaceWell;
            _rowPacs.BadgeFg = pacsOk ? Tokens.Accent : Tokens.TextSecondary;
            _rowPacs.Invalidate();

            RefreshInstallStateRow();
        }

        private void RefreshInstallStateRow()
        {
            bool installed = InstallerCore.IsAlreadyInstalled(_opts.InstallDir);
            _rowState.DotColor = installed ? Tokens.Accent : Tokens.TextTertiary;
            _rowState.ValueText = installed ? "已存在舊版安裝 · 將升級更新檔案" : "首次安裝於此電腦";
            _rowState.BadgeText = installed ? "升級" : "全新安裝";
            _rowState.BadgeBg = installed ? Tokens.AccentSoft : Tokens.SurfaceWell;
            _rowState.BadgeFg = installed ? Tokens.Accent : Tokens.TextSecondary;
            _rowState.Invalidate();

            _btnUninstall.Visible = installed && !_uninstallMode;
            if (!_uninstallMode) _btnPrimary.Text = installed ? "升級安裝" : "立即安裝";
        }

        private void SetBusy(bool busy)
        {
            _btnPrimary.Enabled = !busy;
            _btnCancel.Enabled = !busy;
            _btnUninstall.Enabled = !busy;
            _chkJre.Enabled = !busy;
            _chkShortcuts.Enabled = !busy;
            _chkAutoStart.Enabled = !busy;
            _chkLaunch.Enabled = !busy;
            _txtDir.Enabled = !busy;
        }

        private void StartAction(bool uninstall)
        {
            if (!uninstall && _opts.InstallJreBridge)
            {
                bool jreOk = !string.IsNullOrEmpty(_opts.JrePath) && Directory.Exists(Path.Combine(_opts.JrePath, "lib", "ext"));
                if (!jreOk)
                {
                    DialogResult dr = MessageBox.Show(
                        this,
                        "目前未找到有效的 Java 1.4.2 JRE（包含 lib\\ext）：\n" + (_opts.JrePath ?? "(空)") + "\n\n未套用 Java 橋接修正將無法偵測報告打字與攔截 F2/F3。\n要「繼續僅安裝主程式」嗎？（建議選「否」並先按上方「變更...」指定同仁電腦的 j2re1.4.2 路徑）",
                        "未找到 Java 1.4.2 JRE",
                        MessageBoxButtons.YesNo,
                        MessageBoxIcon.Warning,
                        MessageBoxDefaultButton.Button2
                    );
                    if (dr != DialogResult.Yes) return;
                }
            }

            SetBusy(true);
            _progress.Value = 5;

            Thread t = new Thread(delegate()
            {
                try
                {
                    Action<int, string> report = delegate(int pct, string msg)
                    {
                        BeginInvoke((MethodInvoker)delegate
                        {
                            _progress.Value = Math.Max(0, Math.Min(100, pct));
                            _lblStep.ForeColor = Tokens.TextPrimary;
                            _lblStep.Text = msg;
                        });
                    };

                    if (uninstall) InstallerCore.RunUninstall(_opts, report);
                    else InstallerCore.RunInstall(_opts, report);

                    BeginInvoke((MethodInvoker)delegate
                    {
                        _btnCancel.Enabled = true;
                        _btnCancel.Text = "完成關閉";
                        _btnPrimary.Visible = false;
                        _btnUninstall.Visible = false;
                        if (!uninstall && _opts.InstallJreBridge && InstallerCore.IsLegacyJavaRisRunning())
                        {
                            _lblStep.ForeColor = Tokens.Warning;
                            _lblStep.Text = "安裝完成！請重新啟動一次 Java 報告系統以啟用 F2/F3 攔截與打字偵測。";
                        }
                        else
                        {
                            _lblStep.ForeColor = Tokens.Success;
                        }
                        AcceptButton = null;
                        RefreshEnv();
                        if (!uninstall && _opts.UpgradeMode)
                        {
                            System.Windows.Forms.Timer autoClose = new System.Windows.Forms.Timer { Interval = 1500 };
                            autoClose.Tick += delegate
                            {
                                autoClose.Stop();
                                autoClose.Dispose();
                                Close();
                            };
                            autoClose.Start();
                        }
                    });
                }
                catch (Exception ex)
                {
                    BeginInvoke((MethodInvoker)delegate
                    {
                        SetBusy(false);
                        _lblStep.ForeColor = Tokens.Danger;
                        _lblStep.Text = "失敗：" + ex.Message;
                        MessageBox.Show(this, ex.ToString(), "作業發生錯誤", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    });
                }
            });
            t.IsBackground = true;
            t.Start();
        }

        [DllImport("user32.dll")]
        private static extern bool PrintWindow(IntPtr hwnd, IntPtr hdcBlt, uint nFlags);

        public void RenderDemoScreenshot(string pngPath)
        {
            _bannerRis.Visible = false;
            Shown += delegate
            {
                Refresh();
                Application.DoEvents();
                Thread.Sleep(80);
                Application.DoEvents();
                Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(pngPath)));
                using (Bitmap bmp = new Bitmap(Width, Height))
                {
                    using (Graphics g = Graphics.FromImage(bmp))
                    {
                        IntPtr hdc = g.GetHdc();
                        bool ok = PrintWindow(Handle, hdc, 2);
                        g.ReleaseHdc(hdc);
                        if (!ok)
                        {
                            DrawToBitmap(bmp, new Rectangle(0, 0, Width, Height));
                        }
                    }
                    bmp.Save(pngPath, ImageFormat.Png);
                }
                Close();
            };
            Application.Run(this);
        }
    }

    internal static class Program
    {
        [STAThread]
        public static int Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            InstallOptions opts = new InstallOptions();
            bool quiet = false;
            bool doInstall = false;
            bool doUninstall = false;
            string demoPng = null;

            foreach (string raw in args)
            {
                string a = raw.Trim();
                if (a.Equals("/quiet", StringComparison.OrdinalIgnoreCase)) quiet = true;
                else if (a.Equals("/install", StringComparison.OrdinalIgnoreCase)) doInstall = true;
                else if (a.Equals("/uninstall", StringComparison.OrdinalIgnoreCase)) doUninstall = true;
                else if (a.Equals("/upgrade", StringComparison.OrdinalIgnoreCase)) opts.UpgradeMode = true;
                else if (a.Equals("/no-shortcuts", StringComparison.OrdinalIgnoreCase)) opts.CreateShortcuts = false;
                else if (a.Equals("/no-run", StringComparison.OrdinalIgnoreCase)) opts.AutoStart = false;
                else if (a.Equals("/no-launch", StringComparison.OrdinalIgnoreCase)) opts.LaunchAfterInstall = false;
                else if (a.Equals("/no-arp", StringComparison.OrdinalIgnoreCase)) opts.RegisterArp = false;
                else if (a.Equals("/no-jre", StringComparison.OrdinalIgnoreCase)) opts.InstallJreBridge = false;
                else if (a.StartsWith("/dir=", StringComparison.OrdinalIgnoreCase)) { opts.InstallDir = a.Substring(5).Trim('"'); opts.HasDirOverride = true; }
                else if (a.StartsWith("/jre=", StringComparison.OrdinalIgnoreCase)) { opts.JrePath = a.Substring(5).Trim('"'); opts.HasJreOverride = true; }
                else if (a.StartsWith("/demo-screenshot=", StringComparison.OrdinalIgnoreCase)) demoPng = a.Substring(17).Trim('"');
            }

            if (!string.IsNullOrEmpty(demoPng))
            {
                using (SetupForm f = new SetupForm(opts, false))
                {
                    f.RenderDemoScreenshot(demoPng);
                }
                return 0;
            }

            InstallerCore.ApplySavedInstallLocations(opts);

            if (quiet && (doInstall || doUninstall))
            {
                if (doUninstall) InstallerCore.RunUninstall(opts, delegate { });
                else InstallerCore.RunInstall(opts, delegate { });
                return 0;
            }

            Application.Run(new SetupForm(opts, doUninstall));
            return 0;
        }
    }
}
