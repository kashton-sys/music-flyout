# Creates (or removes) the Start menu and sign-in shortcuts for Music Flyout for Windows.
param([string]$AppDir, [switch]$Remove)
$name = "Music Flyout for Windows.lnk"
$oldName = "Now Playing Flyout.lnk"  # the app's earlier name
$programs = [Environment]::GetFolderPath("Programs")
$startupDir = [Environment]::GetFolderPath("Startup")
$menu = Join-Path $programs $name
$startup = Join-Path $startupDir $name
# Shortcuts under the earlier name are always cleared away, so there are never two.
Remove-Item -LiteralPath (Join-Path $programs $oldName), (Join-Path $startupDir $oldName) -ErrorAction SilentlyContinue
if ($Remove) {
    Remove-Item -LiteralPath $menu, $startup -ErrorAction SilentlyContinue
    exit 0
}
$shell = New-Object -ComObject WScript.Shell
foreach ($item in @(@($menu, ""), @($startup, " --background"))) {
    $link = $shell.CreateShortcut($item[0])
    $link.TargetPath = Join-Path $AppDir "venv\Scripts\pythonw.exe"
    $link.Arguments = '"' + (Join-Path $AppDir "now_playing_flyout.pyw") + '"' + $item[1]
    $link.WorkingDirectory = $AppDir
    $link.Description = "Music Flyout for Windows"
    $link.Save()
}
