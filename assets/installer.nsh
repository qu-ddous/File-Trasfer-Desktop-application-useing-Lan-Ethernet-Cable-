!macro customInstall
  ; Automatically configure Windows Defender Firewall for WireDrop (all network profiles)
  ExecWait 'netsh advfirewall firewall delete rule name="WireDrop Transfer TCP 52521"'
  ExecWait 'netsh advfirewall firewall add rule name="WireDrop Transfer TCP 52521" dir=in action=allow protocol=TCP localport=52521 profile=any'
  ExecWait 'netsh advfirewall firewall delete rule name="WireDrop Discovery UDP 52520"'
  ExecWait 'netsh advfirewall firewall add rule name="WireDrop Discovery UDP 52520" dir=in action=allow protocol=UDP localport=52520 profile=any'
  ExecWait 'netsh advfirewall firewall delete rule name="WireDrop Web Share TCP 52522"'
  ExecWait 'netsh advfirewall firewall add rule name="WireDrop Web Share TCP 52522" dir=in action=allow protocol=TCP localport=52522 profile=any'
  ExecWait 'netsh advfirewall firewall delete rule name="WireDrop Desktop App"'
  ExecWait 'netsh advfirewall firewall add rule name="WireDrop Desktop App" dir=in action=allow program="$INSTDIR\WireDrop.exe" profile=any'
  ExecWait 'netsh advfirewall firewall delete rule name="WireDrop Backend Engine"'
  ExecWait 'netsh advfirewall firewall add rule name="WireDrop Backend Engine" dir=in action=allow program="$INSTDIR\resources\backend\run.exe" profile=any'
!macroend
