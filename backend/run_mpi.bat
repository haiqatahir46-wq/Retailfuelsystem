@echo off
rem Runs PARCO's parallel analytics with MPI on the real data.
rem Double-click it for 4 processes, or type "run_mpi.bat 2" for 2.
rem Needs Microsoft MPI (MS-MPI); mpi4py is installed here the first time.
cd /d "%~dp0"
title PARCO parallel analytics (MPI)
set "MPIEXEC=%MSMPI_BIN%mpiexec.exe"
if not exist "%MPIEXEC%" set "MPIEXEC=C:\Program Files\Microsoft MPI\Bin\mpiexec.exe"
if not exist "%MPIEXEC%" (
  echo Microsoft MPI isn't installed. Install MS-MPI from Microsoft ^(msmpisetup.exe^),
  echo then run this again.
  goto :end
)
".venv\Scripts\python.exe" -c "import mpi4py" 2>nul || ".venv\Scripts\python.exe" -m pip install -r requirements-mpi.txt
set P=4
if not "%~1"=="" set P=%~1
"%MPIEXEC%" -n %P% ".venv\Scripts\python.exe" -m mpi_analytics
:end
echo.
pause
