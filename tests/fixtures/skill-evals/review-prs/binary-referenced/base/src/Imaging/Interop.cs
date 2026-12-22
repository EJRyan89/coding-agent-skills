using System.Runtime.InteropServices;

namespace Example.Imaging;

internal static class Interop
{
    [DllImport("Foo.Interop", CallingConvention = CallingConvention.Cdecl)]
    internal static extern int foo_resize(byte[] pixels, int width, int height, int scale);
}
