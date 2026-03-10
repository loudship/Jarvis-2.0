$out = 'C:\Jarvis\tmp_genesis_smoke_admin.out'
$isAdmin = [bool](([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator))
Set-Content -Path $out -Value ('is_admin=' + $isAdmin)
C:\Jarvis\.venv\Scripts\python.exe C:\Jarvis\tmp_genesis_smoke.py | Add-Content -Path $out
