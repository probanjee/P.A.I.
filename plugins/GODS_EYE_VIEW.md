# God’s Eye View

PAI discovers `gods_eye_view.py` at startup. Ask PAI to open God’s Eye View, check its status, or stop it. The viewer opens in your default browser on a local address. PAI stops the server it started when PAI exits.

The viewer is a separate checkout in `vendor/gods-eye-view`. To install it on another machine, install Node.js 24.14 or later in the 24.x series, then run these commands from the PAI folder.

```powershell
git clone https://github.com/bilawalsidhu/gods-eye-view.git vendor/gods-eye-view
Set-Location vendor/gods-eye-view
npm ci --no-audit --no-fund
```

Some optional imagery providers require their own keys. Configure those in the viewer if needed. Restart PAI after adding the plugin.
