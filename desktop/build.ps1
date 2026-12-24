$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $root
$tmp = Join-Path $root 'data\desktop-build'
$runtime = Join-Path $PSScriptRoot 'runtime'
New-Item -ItemType Directory -Force $tmp,$runtime | Out-Null
$env:TMP=$tmp
$env:TEMP=$tmp
$zip = Join-Path $tmp 'wv.zip'
if (!(Test-Path $zip)) {
    curl.exe -fsSL --retry 2 --max-time 180 'https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.2903.40/microsoft.web.webview2.1.0.2903.40.nupkg' -o $zip
    if ($LASTEXITCODE) { throw 'Download failed' }
}
if ((Get-FileHash $zip).Hash -ne 'ef128016dd1e51c59178c827ed5b8aa3322c57afa8675d930f8109505542ad74') { throw 'Invalid SDK hash' }
Add-Type -AssemblyName System.IO.Compression.FileSystem,System.Drawing
$archive = [IO.Compression.ZipFile]::OpenRead($zip)
try {
    foreach ($path in 'lib/net462/Microsoft.Web.WebView2.Core.dll','lib/net462/Microsoft.Web.WebView2.WinForms.dll','runtimes/win-x64/native/WebView2Loader.dll','LICENSE.txt','NOTICE.txt') {
        $entry = $archive.GetEntry($path)
        $out = Join-Path $runtime $entry.Name
        $source = $entry.Open()
        try { $expected = (Get-FileHash -InputStream $source).Hash }
        finally { $source.Dispose() }
        if (!(Test-Path $out) -or (Get-FileHash $out).Hash -ne $expected) {
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry,$out,$true)
        }
    }
} finally { $archive.Dispose() }
# 用矢量绘制显示器和指针，生成 Windows 可执行文件图标。
$bitmap = [Drawing.Bitmap]::new(64,64)
$g = [Drawing.Graphics]::FromImage($bitmap)
$g.SmoothingMode='AntiAlias'
$blue = [Drawing.SolidBrush]::new([Drawing.Color]::FromArgb(20,112,235))
$pen = [Drawing.Pen]::new([Drawing.Color]::White,4)
$g.FillEllipse($blue,0,0,63,63)
$g.DrawRectangle($pen,12,16,38,25)
$g.DrawLine($pen,31,41,31,48)
$g.DrawLine($pen,21,48,41,48)
$g.FillPolygon([Drawing.Brushes]::White,[Drawing.Point[]]@([Drawing.Point]::new(34,26),[Drawing.Point]::new(54,37),[Drawing.Point]::new(44,39),[Drawing.Point]::new(39,49)))
$icon = [Drawing.Icon]::FromHandle($bitmap.GetHicon())
$stream = [IO.File]::Create("$tmp\app.ico")
try { $icon.Save($stream) } finally { $stream.Dispose(); $icon.Dispose(); $blue.Dispose(); $pen.Dispose(); $g.Dispose(); $bitmap.Dispose() }
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /platform:x64 /optimize+ /utf8output /codepage:65001 "/win32icon:$tmp\app.ico" /out:FreefallRemote.exe /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Web.Extensions.dll "/r:$runtime\Microsoft.Web.WebView2.Core.dll" "/r:$runtime\Microsoft.Web.WebView2.WinForms.dll" desktop\Program.cs desktop\Startup.cs desktop\ConsoleWindow.cs
if ($LASTEXITCODE) { throw 'Compilation failed' }
Get-Item FreefallRemote.exe | Select-Object FullName,Length
