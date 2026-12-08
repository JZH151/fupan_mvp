@echo off
chcp 65001 >nul
cd /d "%~dp0"

set SDK=%LOCALAPPDATA%\Android\Sdk
set BT=%SDK%\build-tools\36.0.0
set JAR=%SDK%\platforms\android-36.1\android.jar
set KEY=%USERPROFILE%\.android\debug.keystore

echo [1/6] compile resources...
"%BT%\aapt2.exe" compile --dir src/main/res -o build\compiled.flata
if errorlevel 1 goto :fail

echo [2/6] link resources...
"%BT%\aapt2.exe" link -o build\base.apk -I "%JAR%" --manifest src/main/AndroidManifest.xml -R build\compiled.flata --java gen --min-sdk-version 24 --target-sdk-version 36 --auto-add-overlay
if errorlevel 1 goto :fail

echo [3/6] compile java...
if not exist build\classes mkdir build\classes
javac -source 8 -target 8 -cp "%JAR%" -d build\classes gen\com\jzh151\fupanbox\R.java src\main\java\com\jzh151\fupanbox\MainActivity.java
if errorlevel 1 goto :fail

echo [4/6] build dex...
"%BT%\d8.bat" --lib "%JAR%" --output build\ --min-api 24 build\classes\com\jzh151\fupanbox\*.class
if errorlevel 1 goto :fail

echo [5/6] package apk...
copy /Y build\base.apk build\unsigned.apk >nul
cd build
"%BT%\aapt.exe" add unsigned.apk classes.dex
"%BT%\zipalign.exe" -f 4 unsigned.apk aligned.apk
cd ..

echo [6/6] sign apk...
"%BT%\apksigner.bat" sign --ks "%KEY%" --ks-key-alias androiddebugkey --ks-pass pass:android --key-pass pass:android --out build\FupanBox.apk build\aligned.apk
if errorlevel 1 goto :fail

copy /Y build\FupanBox.apk ..\FupanBox.apk >nul
echo.
echo DONE: %~dp0..\FupanBox.apk
"%BT%\apksigner.bat" verify build\FupanBox.apk
goto :end

:fail
echo BUILD FAILED
exit /b 1

:end
