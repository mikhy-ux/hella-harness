#!/bin/sh
# Instala o Hella Harness na home do usuário. Sem sudo.
set -eu
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/.local/share/hella-app"
mkdir -p "$DEST/ui" "$HOME/.local/bin" "$HOME/.local/share/applications"
cp "$SRC"/*.py "$DEST/"
cp "$SRC/ui/full.html" "$SRC/ui/index.html" "$DEST/ui/"
cp "$SRC/ui/hella.png" "$DEST/ui/" 2>/dev/null || true  # ícone opcional
cat > "$HOME/.local/bin/hella" <<EOF
#!/bin/sh
exec python3 "$DEST/hella.py" "\$@"
EOF
chmod +x "$HOME/.local/bin/hella"
cat > "$HOME/.local/share/applications/ai.muse.Hella.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Hella
Comment=Interface desktop própria pro Muse
Exec=$HOME/.local/bin/hella
Icon=$DEST/ui/hella.png
Categories=Network;Chat;
Terminal=false
EOF
echo "Instalado. Rode: hella"
echo "A2A opcional: python3 $DEST/a2a_server.py"
