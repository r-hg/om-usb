
@echo off
rem Open an x64 Native Tools Command Prompt for VS 2022 first. Compile in a private working folder.
cl /nologo /D_CRT_SECURE_NO_WARNINGS /EHsc /O2 /MT /std:c++17 /W3 /Fo"%TEMP%\u5-wpd.obj" "%~dp0live1-wpd.cpp" /Fe:live1-wpd.exe /link /Brepro PortableDeviceGuids.lib ole32.lib oleaut32.lib
