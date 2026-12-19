// Generated from profile.json. Rebuild and test after every edit.
#pragma once
static constexpr char BODY_SHA[]="415a5ffb1488c5e398e4b31520d77e811ef3104dce406c6fb2db9a4b1e412f8c";
static constexpr wchar_t DEV_HEAD[]=LR"(\\?\usb#vid_07b4&pid_012f#)";
static constexpr wchar_t DEV_TAIL[]=L"#{6ac27878-a6fa-4155-ba85-f98f491d4f33}";
static constexpr DWORD BODY_FIXED[]={8,492,24,96,128,1024,128,12};
static constexpr DWORD PIXELS=537600, CHUNK=262144, FRAME_MAX=153616;
static bool allowedRate(DWORD a){return a==0 || a==15 || a==30;}
static bool allowedKey(DWORD a){return a==4 || a==5 || a==6 || a==7 || a==8 || a==137 || a==256 || a==4613 || a==4616 || a==4644;}
static bool allowedRead(DWORD a){return a==2 || a==3 || a==4 || a==6 || a==9 || a==24 || a==111 || a==290 || a==3281;}
static bool allowedMode(DWORD a){return false;}
static bool allowedWrite(DWORD sid,DWORD value){return value>=1 && ((sid==3 && value<=4) || (sid==4 && value<=43) || (sid==6 && value<=25));}
