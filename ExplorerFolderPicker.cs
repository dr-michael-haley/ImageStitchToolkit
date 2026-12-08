// Windows PowerShell ships with the .NET Framework tree-only folder dialog.
// Use the Shell common item dialog for its Explorer navigation and address bar.
using System;
using System.Runtime.InteropServices;
using System.Text;

public static class ExplorerFolderPicker
{
    private delegate bool WindowVisitor(IntPtr window, IntPtr context);
    [DllImport("user32.dll")]
    private static extern bool EnumWindows(WindowVisitor visitor, IntPtr context);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetWindowText(IntPtr window, StringBuilder title, int capacity);
    [DllImport("user32.dll")]
    private static extern bool IsWindowVisible(IntPtr window);

    // The requesting tab temporarily includes the workstation's port in its
    // title. Only its visible window on this desktop can own the modal picker.
    public static IntPtr FindBrowserOwner(string tabTitle)
    {
        if (String.IsNullOrEmpty(tabTitle)) return IntPtr.Zero;
        var owner = IntPtr.Zero;
        var title = new StringBuilder(512);
        EnumWindows(delegate(IntPtr window, IntPtr context) {
            if (IsWindowVisible(window) && GetWindowText(window, title, title.Capacity) > 0 &&
                title.ToString().IndexOf(tabTitle, StringComparison.Ordinal) >= 0)
            {
                owner = window;
                return false;
            }
            return true;
        }, IntPtr.Zero);
        return owner;
    }

    [ComImport, Guid("42F85136-DB7E-439C-85F1-E4075D135FC8"),
     InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IFileDialog
    {
        [PreserveSig] int Show(IntPtr owner);
        void SetFileTypes(uint count, IntPtr filters);
        void SetFileTypeIndex(uint index);
        void GetFileTypeIndex(out uint index);
        void Advise(IntPtr events, out uint cookie);
        void Unadvise(uint cookie);
        void SetOptions(uint flags);
        void GetOptions(out uint flags);
        void SetDefaultFolder(IShellItem folder);
        void SetFolder(IShellItem folder);
        void GetFolder(out IShellItem folder);
        void GetCurrentSelection(out IShellItem item);
        void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string name);
        void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string name);
        void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
        void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
        void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
        void GetResult(out IShellItem item);
        [PreserveSig] int AddPlace(IShellItem item, uint placement);
    }

    [ComImport, Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"),
     InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IShellItem
    {
        void BindToHandler(IntPtr context, ref Guid handler, ref Guid iid, out IntPtr result);
        void GetParent(out IShellItem parent);
        void GetDisplayName(uint format, [MarshalAs(UnmanagedType.LPWStr)] out string name);
    }

    [DllImport("shell32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int SHCreateItemFromParsingName(
        string path, IntPtr context, ref Guid iid, out IShellItem item);

    public static string Choose(IntPtr owner, string title, string start, string[] sharedDrives)
    {
        var classId = new Guid("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7");
        var dialog = (IFileDialog)Activator.CreateInstance(Type.GetTypeFromCLSID(classId));
        IShellItem folder = null, result = null;
        try
        {
            const uint pickFolders = 0x20, forceFileSystem = 0x40, pathMustExist = 0x800;
            uint options;
            dialog.GetOptions(out options);
            dialog.SetOptions(options | pickFolders | forceFileSystem | pathMustExist);
            dialog.SetTitle(title);
            var iid = typeof(IShellItem).GUID;
            // Each FDAP_TOP insertion goes above the previous shortcut.
            for (int i = sharedDrives.Length - 1; i >= 0; --i)
            {
                IShellItem place;
                if (String.IsNullOrEmpty(sharedDrives[i]) ||
                    SHCreateItemFromParsingName(sharedDrives[i], IntPtr.Zero, ref iid, out place) < 0) continue;
                const uint top = 1;
                try { dialog.AddPlace(place, top); } // An unavailable shortcut need not block browsing.
                finally { Marshal.ReleaseComObject(place); }
            }
            if (System.IO.Directory.Exists(start))
            {
                Marshal.ThrowExceptionForHR(SHCreateItemFromParsingName(start, IntPtr.Zero, ref iid, out folder));
                dialog.SetFolder(folder);
            }
            int status = dialog.Show(owner);
            if (status == unchecked((int)0x800704C7)) return null; // User cancelled.
            Marshal.ThrowExceptionForHR(status);
            dialog.GetResult(out result);
            const uint fileSystemPath = 0x80058000;
            string path;
            result.GetDisplayName(fileSystemPath, out path);
            return path;
        }
        finally
        {
            if (result != null) Marshal.ReleaseComObject(result);
            if (folder != null) Marshal.ReleaseComObject(folder);
            Marshal.ReleaseComObject(dialog);
        }
    }
}
