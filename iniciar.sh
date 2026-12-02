#!/usr/bin/env bash
# Lanzador para Kali/Debian: crea un entorno virtual si hace falta y arranca.
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
    echo "Falta python3. Instálalo con: sudo apt install python3 python3-venv"
    exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
    echo "Creando entorno virtual en .venv ..."
    if ! python3 -m venv .venv; then
        echo
        echo "No se pudo crear el entorno virtual."
        echo "En Kali/Debian instala primero: sudo apt install python3-venv"
        exit 1
    fi
fi

# shellcheck disable=SC1091
source .venv/bin/activate

if ! python -c "import pygame" >/dev/null 2>&1; then
    echo "Instalando pygame-ce (solo la primera vez) ..."
    python -m pip install --upgrade pip
    python -m pip install -r requirements.txt
fi

exec python reproductor.py "$@"
