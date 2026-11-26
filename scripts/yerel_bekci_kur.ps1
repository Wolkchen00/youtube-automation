# Ucretsiz yayin yerel bekcisini Windows Gorev Zamanlayicisi'na KAYDEDER (calistirmaz).
#
# Gorev 10 dakikada bir su komutu kosar (pencere acmadan, pythonw):
#   python -m core.ucretsiz_yayin bekci --github
# Bekci: saati gelen Instagram paylasimlari, zamanli YouTube videolarinin ilk yorumlari,
# haftalik Instagram anahtar yenilemesi (+ GitHub secret kopyasi), oto mesaj.
#
# Kullanim (PowerShell, bu depo kokunden ya da her yerden):
#   powershell -ExecutionPolicy Bypass -File scripts\yerel_bekci_kur.ps1            # kaydet
#   powershell -ExecutionPolicy Bypass -File scripts\yerel_bekci_kur.ps1 -GithubYok # GitHub'a yazmadan
#   powershell -ExecutionPolicy Bypass -File scripts\yerel_bekci_kur.ps1 -Kaldir    # kaydi sil
#   powershell -ExecutionPolicy Bypass -File scripts\yerel_bekci_kur.ps1 -Goster    # yalniz ne yapacagini yaz
#
# Gorev kullanicinin oturumuyla kosar (gh ve secrets_local/ ona ait). Bilgisayari UYANDIRMAZ
# (10 dakikada bir uyandirmak PC'yi hic uyutmazdi); kacirilan tur bilgisayar acilinca kosar
# (StartWhenAvailable). PC kapali/uykudayken saati gelen IG paylasimi gec cikar (bekci.py siniri).
# Ust uste binmez (IgnoreNew); bekci ayrica kendi kilidini tutar.
param(
    [switch]$Kaldir,
    [switch]$GithubYok,
    [switch]$Goster,
    [string]$GorevAdi = "UcretsizYayinBekci",
    [int]$Dakika = 10
)

$ErrorActionPreference = "Stop"
$Depo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

if ($Kaldir) {
    if ($Goster) { Write-Output "silinecek gorev: $GorevAdi"; exit 0 }
    Unregister-ScheduledTask -TaskName $GorevAdi -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output "gorev silindi (varsa): $GorevAdi"
    exit 0
}

$Python = (Get-Command python -ErrorAction Stop).Source
$Pythonw = Join-Path (Split-Path $Python) "pythonw.exe"
if (-not (Test-Path $Pythonw)) { throw "pythonw.exe bulunamadi: $Pythonw" }

$Arguman = "-X utf8 -m core.ucretsiz_yayin bekci"
if (-not $GithubYok) { $Arguman = "$Arguman --github" }

$Eylem = New-ScheduledTaskAction -Execute $Pythonw -Argument $Arguman -WorkingDirectory $Depo
$Tetik = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes $Dakika)
$Ayar = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 50) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$Kullanici = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$Kimlik = New-ScheduledTaskPrincipal -UserId $Kullanici -LogonType Interactive -RunLevel Limited

Write-Output "gorev     : $GorevAdi (her $Dakika dakika)"
Write-Output "komut     : $Pythonw $Arguman"
Write-Output "klasor    : $Depo"
Write-Output "kullanici : $Kullanici"
if ($Goster) { Write-Output "GOSTER: kayit yapilmadi."; exit 0 }

Register-ScheduledTask -TaskName $GorevAdi -Action $Eylem -Trigger $Tetik -Settings $Ayar `
    -Principal $Kimlik -Description "Ucretsiz yayin yerel bekcisi (core.ucretsiz_yayin bekci)" -Force | Out-Null
Write-Output "kaydedildi. Durum: python -m core.ucretsiz_yayin kuyruk liste"
