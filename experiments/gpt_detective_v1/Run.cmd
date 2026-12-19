@echo off
setlocal
cd /d "%~dp0"
echo [1] Offline - Gallery
echo [2] Offline - Queue
echo [3] Ollama - Gallery
echo [4] Ollama - Ask your own questions
echo [5] Tests
echo [6] Ollama - Automatic open inquiry demo
choice /C 123456 /N /M "Choose 1-6: "
if errorlevel 6 goto auto
if errorlevel 5 goto tests
if errorlevel 4 goto interactive
if errorlevel 3 goto local
if errorlevel 2 goto queue
python -B main.py
goto finish
:queue
python -B main.py --case queue
goto finish
:local
python -B main.py --mode ollama
goto finish
:interactive
python -B main.py --mode ollama --interactive my_case.json
goto finish
:auto
python -B main.py --mode ollama --adapter sample_adapter:create --rounds 3
goto finish
:tests
python -B -m unittest -v
:finish
pause
