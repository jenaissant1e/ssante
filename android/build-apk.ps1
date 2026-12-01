<#
.SYNOPSIS
    Build and sign the IVY INF Android APK without Gradle.

.DESCRIPTION
    Uses aapt2, javac, d8, zipalign and apksigner straight from the Android
    build tools, so the build needs no Gradle download and no Maven cache.
    A Gradle project is kept beside it for Android Studio.

.PARAMETER SdkRoot
    Android SDK root. Defaults to ANDROID_HOME, ANDROID_SDK_ROOT, then the
    local toolchain path used on this machine.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\build-apk.ps1
#>
[CmdletBinding()]
param(
    [string]$SdkRoot = "",
    [string]$VersionName = "1.2.1",
    [int]$VersionCode = 4,
    [string]$Output = ""
)

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$main = Join-Path $here "app\src\main"
$build = Join-Path $here "build"
$dist = if ($Output) { $Output } else { Join-Path $here "dist" }
$keystore = Join-Path $here "keystore\ivy-sideload.jks"
$storePass = "ivyinf-android"

function Fail($message) { throw $message }

if (-not $SdkRoot) {
    foreach ($candidate in @($env:ANDROID_HOME, $env:ANDROID_SDK_ROOT, "C:\Users\Administrator\Downloads\tools\android", (Join-Path $env:LOCALAPPDATA "Android\Sdk"))) {
        if ($candidate -and (Test-Path $candidate)) { $SdkRoot = $candidate; break }
    }
}
if (-not $SdkRoot -or -not (Test-Path $SdkRoot)) { Fail "Android SDK not found. required: ANDROID_HOME (or -SdkRoot)" }

$btDir = Get-ChildItem (Join-Path $SdkRoot "build-tools") -Directory -ErrorAction SilentlyContinue |
    Where-Object { Test-Path (Join-Path $_.FullName "aapt2.exe") } |
    Sort-Object Name -Descending | Select-Object -First 1
if (-not $btDir) { Fail "aapt2 not found under $SdkRoot\build-tools. required: build-tools;34.0.0" }

$platformDir = Get-ChildItem (Join-Path $SdkRoot "platform") -Directory -ErrorAction SilentlyContinue |
    Where-Object { Test-Path (Join-Path $_.FullName "android.jar") } |
    Sort-Object Name -Descending | Select-Object -First 1
if (-not $platformDir) { Fail "android.jar not found under $SdkRoot\platform. required: platforms;android-35" }

$jdk = if ($env:JAVA_HOME -and (Test-Path (Join-Path $env:JAVA_HOME "bin\javac.exe"))) { $env:JAVA_HOME } else { $null }
if (-not $jdk) {
    foreach ($dir in @(Get-ChildItem $SdkRoot -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -like "jdk*" })) {
        if (Test-Path (Join-Path $dir.FullName "bin\javac.exe")) { $jdk = $dir.FullName; break }
        $inner = Get-ChildItem $dir.FullName -Directory -ErrorAction SilentlyContinue |
            Where-Object { Test-Path (Join-Path $_.FullName "bin\javac.exe") } | Select-Object -First 1
        if ($inner) { $jdk = $inner.FullName; break }
    }
}
if (-not $jdk) { Fail "JDK not found. required: JAVA_HOME (JDK 17)" }

$aapt2 = Join-Path $btDir.FullName "aapt2.exe"
$d8 = Join-Path $btDir.FullName "d8.bat"
$zipalign = Join-Path $btDir.FullName "zipalign.exe"
$apksigner = Join-Path $btDir.FullName "apksigner.bat"
$androidJar = Join-Path $platformDir.FullName "android.jar"
$javac = Join-Path $jdk "bin\javac.exe"
$keytool = Join-Path $jdk "bin\keytool.exe"

$env:JAVA_HOME = $jdk
$env:Path = (Join-Path $jdk "bin") + ";" + $env:Path

foreach ($tool in @($aapt2, $d8, $zipalign, $apksigner, $javac, $keytool)) {
    if (-not (Test-Path $tool)) { Fail "missing tool: $tool" }
}

Write-Host "sdk      $SdkRoot"
Write-Host "tools    $($btDir.Name)"
Write-Host "platform $($platformDir.Name)"
Write-Host "jdk      $(Split-Path $jdk -Leaf)"

Remove-Item -Recurse -Force $build -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $build, $dist, (Split-Path $keystore) | Out-Null

# Manifest gets its package attribute here so the Gradle copy stays AGP 8 clean.
$manifestSource = Get-Content (Join-Path $main "AndroidManifest.xml") -Raw
$manifest = Join-Path $build "AndroidManifest.xml"
$manifestSource.Replace('<manifest xmlns:android="http://schemas.android.com/apk/res/android">',
    '<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="rocks.iii.ivy">') |
    Set-Content $manifest -Encoding UTF8

Write-Host "== aapt2 compile"
& $aapt2 compile --dir (Join-Path $main "res") -o (Join-Path $build "res.zip")
if ($LASTEXITCODE -ne 0) { Fail "aapt2 compile failed" }

Write-Host "== aapt2 link"
& $aapt2 link -o (Join-Path $build "base.apk") -I $androidJar --manifest $manifest `
    --java (Join-Path $build "gen") --min-sdk-version 26 --target-sdk-version 35 `
    --version-code $VersionCode --version-name $VersionName --auto-add-overlay `
    -A (Join-Path $main "assets") (Join-Path $build "res.zip")
if ($LASTEXITCODE -ne 0) { Fail "aapt2 link failed" }

Write-Host "== javac"
$sources = @(Get-ChildItem (Join-Path $main "java") -Recurse -Filter *.java | ForEach-Object { $_.FullName })
$rjava = @(Get-ChildItem (Join-Path $build "gen") -Recurse -Filter *.java | ForEach-Object { $_.FullName })
New-Item -ItemType Directory -Force -Path (Join-Path $build "classes") | Out-Null
$argFile = Join-Path $build "javac.args"
$argList = @("-encoding", "UTF-8", "-source", "11", "-target", "11", "-Xlint:-options",
    "-classpath", $androidJar, "-d", (Join-Path $build "classes"))
$argList += $sources
$argList += $rjava
[System.IO.File]::WriteAllLines($argFile, $argList)
& $javac "@$argFile"
if ($LASTEXITCODE -ne 0) { Fail "javac failed" }

Write-Host "== d8"
New-Item -ItemType Directory -Force -Path (Join-Path $build "dex") | Out-Null
$classes = @(Get-ChildItem (Join-Path $build "classes") -Recurse -Filter *.class | ForEach-Object { $_.FullName })
& $d8 --release --min-api 26 --lib $androidJar --output (Join-Path $build "dex") @classes
if ($LASTEXITCODE -ne 0) { Fail "d8 failed" }

Write-Host "== package"
Add-Type -AssemblyName System.IO.Compression.FileSystem
$apk = Join-Path $build "base.apk"
$zip = [System.IO.Compression.ZipFile]::Open($apk, "Update")
$entry = $zip.GetEntry("classes.dex")
if ($entry) { $entry.Delete() }
[System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
    $zip, (Join-Path $build "dex\classes.dex"), "classes.dex",
    [System.IO.Compression.CompressionLevel]::Optimal) | Out-Null
$zip.Dispose()

Write-Host "== zipalign"
& $zipalign -f -p 4 $apk (Join-Path $build "aligned.apk")
if ($LASTEXITCODE -ne 0) { Fail "zipalign failed" }

if (-not (Test-Path $keystore)) {
    Write-Host "== keystore"
    & $keytool -genkeypair -keystore $keystore -alias ivy -keyalg RSA -keysize 2048 -validity 10000 `
        -storepass $storePass -keypass $storePass -dname "CN=IVY INF, O=IVY, C=US"
    if ($LASTEXITCODE -ne 0) { Fail "keytool failed" }
}

$final = Join-Path $dist ("IVY-INF-android-{0}.apk" -f $VersionName)
Write-Host "== apksigner"
& $apksigner sign --ks $keystore --ks-key-alias ivy --ks-pass "pass:$storePass" --key-pass "pass:$storePass" `
    --out $final (Join-Path $build "aligned.apk")
if ($LASTEXITCODE -ne 0) { Fail "apksigner failed" }

& $apksigner verify --print-certs $final
if ($LASTEXITCODE -ne 0) { Fail "apk verification failed" }

$item = Get-Item $final
$hash = (Get-FileHash $final -Algorithm SHA256).Hash
Write-Host ""
Write-Host "apk      $($item.FullName)"
Write-Host "bytes    $($item.Length)"
Write-Host "sha256   $hash"
exit 0
