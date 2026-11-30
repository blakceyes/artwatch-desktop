param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $version = 'v1.5.0'
    $repo = 'FlanChanXwO/pixiv-cli'
    $cache = 'build/pixiv-client'
    $zip = "$cache/pixiv-cli_1.5.0_windows_amd64.zip"
    $sha = '156896f90577f5a8989c942b3de2668d6d36900672342fe4ddf67be592fa0970'
    New-Item -ItemType Directory -Force -Path $cache, 'dist/tools' | Out-Null
    if (!(Test-Path -LiteralPath $zip)) {
        Invoke-WebRequest "https://github.com/$repo/releases/download/$version/pixiv-cli_1.5.0_windows_amd64.zip" -OutFile $zip
    }
    if ((Get-FileHash -LiteralPath $zip).Hash -ne $sha) { throw 'Unexpected pixiv-cli archive digest' }
    Expand-Archive -LiteralPath $zip -DestinationPath $cache -Force
    Copy-Item -LiteralPath "$cache/pixiv.exe" -Destination 'dist/tools/pixiv.exe' -Force
    Invoke-WebRequest "https://raw.githubusercontent.com/$repo/$version/LICENSE" -OutFile 'dist/tools/pixiv-cli-LICENSE.txt'
    & $Python -m PyInstaller --noconfirm --onefile --windowed --name ArtWatch app.py
    if ($LASTEXITCODE -ne 0) { throw 'ArtWatch build failed' }
    Compress-Archive -Path 'dist/ArtWatch.exe','dist/tools' -DestinationPath 'dist/ArtWatch-Windows-x64.zip' -Force
} finally {
    Pop-Location
}

