[app]

title = Fahad Chat
package.name = fahadchat
package.domain = org.fahedchat
source.dir = .
source.include_exts = py,png,jpg,kv,atlas,ttf,json
version = 0.1

requirements = python3,kivy,requests,arabic-reshaper,python-bidi==0.4.2

orientation = portrait
fullscreen = 0

android.permissions = INTERNET
android.api = 33
android.minapi = 21
android.sdk = 33
android.ndk = 25b
android.build_tools_version = 33.0.2
android.private_storage = True
android.archs = arm64-v8a
android.allow_backup = True
android.accept_sdk_license = True
p4a.branch = master

[buildozer]

log_level = 2
warn_on_root = 1
