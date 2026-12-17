@echo off
setlocal enabledelayedexpansion
REM ===========================================================================
REM graphify_update.bat
REM
REM Manual, no-AI live code-graph refresh + smoke test. Run it any time to
REM check that graphify works for this project.
REM
REM What it does (no LLM, no API key, no token cost):
REM   [1/2] Code-only AST refresh of the live root graph via `graphify update`.
REM   [2/2] Smoke test -- confirm the graph is directed and answers a query.
REM ===========================================================================

REM ---- adjust this to your project's code folder -------------------------------
set "CODE_DIR=src"
REM -----------------------------------------------------------------------------

REM This bat lives in tools\ ; run everything from the repo root so graphify
REM resolves the live graph at .\graphify-out\ (relative to cwd).
pushd "%~dp0.." || exit /b 1

REM Resolve the graphify launcher: prefer PATH, else derive from the interpreter
REM the last build saved (graphify.exe sits next to that python.exe).
set "GRAPHIFY=graphify"
where graphify >nul 2>nul
if errorlevel 1 (
  if exist "graphify-out\.graphify_python" (
    set /p GPY=<graphify-out\.graphify_python
    set "GRAPHIFY=!GPY:python.exe=graphify.exe!"
  ) else (
    echo ERROR: graphify not on PATH and no graphify-out\.graphify_python found.
    echo Build the graph once in Claude:  /graphify %CODE_DIR% --directed
    popd & endlocal & exit /b 1
  )
)

if not exist "graphify-out\graph.json" (
  echo ERROR: graphify-out\graph.json not found.
  echo Build it in Claude:  /graphify %CODE_DIR% --directed
  popd & endlocal & exit /b 1
)
REM The CLI would otherwise build an undirected first graph.
set "GRAPHIFY_OUT=%CD%\graphify-out"
echo === [1/2] code-only AST refresh (no LLM) : %CODE_DIR% ===
"%GRAPHIFY%" update "%CD%\%CODE_DIR%"
if errorlevel 1 goto :command_failed
echo.

echo === [2/2] smoke test: live root graph ===
REM Report directed flag + node count of the LIVE root graph (must be directed:True).
REM Without a saved interpreter any python works; if none runs, the smoke test fails.
set "GPY2=python"
if exist "graphify-out\.graphify_python" set /p GPY2=<graphify-out\.graphify_python
"!GPY2!" -c "import json,sys;d=json.load(open('graphify-out/graph.json',encoding='utf-8'));print('directed:',d.get('directed'),'  nodes:',len(d.get('nodes',[])));sys.exit(0 if d.get('directed') is True else 1)"
if errorlevel 1 goto :command_failed
echo.
echo --- god nodes (top 5) ---
"%GRAPHIFY%" god-nodes --top 5
if errorlevel 1 goto :command_failed
echo.
echo --- sample query ---
"%GRAPHIFY%" query "What are the main modules and how do they connect?" --context call
if errorlevel 1 goto :command_failed

popd
endlocal & exit /b 0

:command_failed
set "EXIT_CODE=%ERRORLEVEL%"
echo ERROR: A graphify command failed with exit code %EXIT_CODE%.
popd
endlocal & exit /b %EXIT_CODE%
