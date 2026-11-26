@echo off
rem Ucretsiz yayin yerel bekcisini Gorev Zamanlayicisi'na kaydeder (calistirmaz).
rem   yerel_bekci_kur.bat            kaydet
rem   yerel_bekci_kur.bat -Kaldir    kaydi sil
rem   yerel_bekci_kur.bat -Goster    yalniz ne yapacagini yaz
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0yerel_bekci_kur.ps1" %*
