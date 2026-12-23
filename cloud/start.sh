set -eu
Xvfb :99 -screen 0 1024x768x24 -nolisten tcp &
sleep 1
x11vnc -display :99 -localhost -rfbport 5900 -forever -nopw -nosel -quiet >/dev/null 2>&1 &
exec python -u server.py
