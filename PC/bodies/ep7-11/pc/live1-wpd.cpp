// WPD transport adapted from the E-P7 PC tool. Fixed photography operations only.
// The card list and the photo copy ask the camera directly with MTP extension commands
// on this service's single open device. The Windows (WPD) object list is never read: Windows caches it for
// the whole USB connection and the camera sends no object-added event, so it never showed the new photo.
#include <windows.h>
#include <PortableDeviceApi.h>
#include <PortableDevice.h>
#include <PortableDeviceTypes.h>
#include <WpdMtpExtensions.h>
#include <bcrypt.h>
#include <stdio.h>
#include <string>
#include <vector>
#include <cwctype>
#include <functional>
#include <map>
#include <stdexcept>

#pragma comment(lib, "PortableDeviceGuids.lib")
#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "oleaut32.lib")
#pragma comment(lib, "bcrypt.lib")


template <class T> static void rel(T*& p) { if (p) { p->Release(); p = nullptr; } }

static bool ok(HRESULT hr, const char* what) {
    if (FAILED(hr)) { fprintf(stderr, "  %s failed: 0x%08lx\n", what, (unsigned long)hr); return false; }
    return true;
}

static IPortableDeviceValues* newValues(const PROPERTYKEY& cmd) {
    IPortableDeviceValues* v = nullptr;
    if (!ok(CoCreateInstance(CLSID_PortableDeviceValues, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&v)), "create values"))
        exit(2);
    v->SetGuidValue(WPD_PROPERTY_COMMON_COMMAND_CATEGORY, cmd.fmtid);
    v->SetUnsignedIntegerValue(WPD_PROPERTY_COMMON_COMMAND_ID, cmd.pid);
    return v;
}

static void setParams(IPortableDeviceValues* v, const std::vector<DWORD>& p) {
    IPortableDevicePropVariantCollection* c = nullptr;
    if (!ok(CoCreateInstance(CLSID_PortableDevicePropVariantCollection, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&c)), "create params"))
        exit(2);
    for (DWORD x : p) {
        PROPVARIANT pv; PropVariantInit(&pv);
        pv.vt = VT_UI4; pv.ulVal = x;
        if(FAILED(c->Add(&pv)))exit(2);
    }
    if(FAILED(v->SetIPortableDevicePropVariantCollectionValue(WPD_PROPERTY_MTP_EXT_OPERATION_PARAMS, c)))exit(2);
    rel(c);
}

static unsigned long sends = 0;   // WPD commands handed to the device; the self-test checks refusals send none

// Sends one WPD command; returns the results (or nullptr on failure, with the reason printed).
static IPortableDeviceValues* send(IPortableDevice* dev, IPortableDeviceValues* in, const char* what) {
    IPortableDeviceValues* out = nullptr;
    sends++;
    HRESULT hr=dev->SendCommand(0,in,&out);
    fprintf(stderr,"%s SendCommand=%08lx\n",what,hr);
    if (!ok(hr,what)||!out)return nullptr;
    HRESULT cmdhr = S_OK;
    if (SUCCEEDED(out->GetErrorValue(WPD_PROPERTY_COMMON_HRESULT, &cmdhr)) && FAILED(cmdhr)) {
        ok(cmdhr, what);
        rel(out);
        return nullptr;
    }
    return out;
}

static DWORD endTransfer(IPortableDevice* dev, PCWSTR ctx) {
    IPortableDeviceValues* e = newValues(WPD_COMMAND_MTP_EXT_END_DATA_TRANSFER);
    e->SetStringValue(WPD_PROPERTY_MTP_EXT_TRANSFER_CONTEXT, ctx);
    IPortableDeviceValues* r = send(dev, e, "end transfer");
    DWORD rc = 0;
    if (r) r->GetUnsignedIntegerValue(WPD_PROPERTY_MTP_EXT_RESPONSE_CODE, &rc);
    rel(r); rel(e);
    return rc;
}

// The only MTP operations this transport can send, each with its fixed data phase and parameter count.
// Anything else is refused here, before any WPD command is built or sent: 0x100B DeleteObject,
// 0x100C SendObjectInfo, 0x100D SendObject, 0x100F FormatStore, 0x9804 SetObjectPropValue and every unknown code.
// No firmware update operation (including 0x9117 through 0x9125) can enter either phase.
// This file has no data-out (write) path at all.
#include "profile.h"
#include "screen_read.h"
struct allowedOp { DWORD op; bool dataIn; size_t params; const char* name; };
static const allowedOp ALLOWED[] = {
    {0x1004, true, 0, "GetStorageIDs"},
    {0x1005, true, 1, "GetStorageInfo"},   // free space and access, which the WPD storage properties gave before
    {0x1007, true, 3, "GetObjectHandles"},
    {0x1008, true, 1, "GetObjectInfo"},
    {0x1009, true, 1, "GetObject"},
    {0x94bc, true, 1, "live status"},
    {0x94bd, false, 5, "live action"},
};
static bool operationListed(DWORD op, bool dataIn, size_t params) {
    for (const auto& a : ALLOWED) if (a.op == op && a.dataIn == dataIn && a.params == params) return true;
    return false;
}
static void gate(DWORD op, bool dataIn, size_t params) {
    if (operationListed(op, dataIn, params)) return;
    fprintf(stderr, "refused MTP operation %04lx (%s, %zu parameters): not on the allowlist\n",
            (unsigned long)op, dataIn ? "data in" : "no data", params);
    throw std::runtime_error("refused MTP operation");
}

// One MTP operation with a data-in phase. The camera must announce exactly `exact` bytes when that is
// nonzero, otherwise at most `limit`. Chunks go to `put`; returns the response code, or 0 if incomplete.
static DWORD mtpRead(IPortableDevice* dev, DWORD op, const std::vector<DWORD>& params, ULONGLONG exact, ULONGLONG limit,
                     const std::function<bool(const BYTE*, DWORD)>& put, ULONGLONG& done) {
    if(op==0x94bc && params.size()==5) {
        if(!screenAllowed(op,params,limit) || exact!=(params[1]==0x5343000e ? 0 : limit))
            throw std::runtime_error("invalid OSD request");
    } else gate(op, true, params.size());
    done = 0;
    IPortableDeviceValues* s = newValues(WPD_COMMAND_MTP_EXT_EXECUTE_COMMAND_WITH_DATA_TO_READ);
    if (FAILED(s->SetUnsignedIntegerValue(WPD_PROPERTY_MTP_EXT_OPERATION_CODE, op))) { rel(s); throw std::runtime_error("operation code"); }
    setParams(s, params);
    IPortableDeviceValues* sr = send(dev, s, "start read");
    rel(s);
    if (!sr) return 0;
    PWSTR ctx = nullptr;
    ULONGLONG total = 0;
    DWORD chunk = 0;
    sr->GetStringValue(WPD_PROPERTY_MTP_EXT_TRANSFER_CONTEXT, &ctx);
    sr->GetUnsignedLargeIntegerValue(WPD_PROPERTY_MTP_EXT_TRANSFER_TOTAL_DATA_SIZE, &total);
    sr->GetUnsignedIntegerValue(WPD_PROPERTY_MTP_EXT_OPTIMAL_TRANSFER_BUFFER_SIZE, &chunk);
    rel(sr);
    if (!ctx) { fprintf(stderr, "  no transfer context\n"); return 0; }
    if (chunk == 0 || chunk > 0x40000) chunk = 0x10000;
    if (exact ? total != exact : total > limit) { endTransfer(dev,ctx); CoTaskMemFree(ctx); return 0; }

    while (done < total) {
        DWORD want = (DWORD)min((ULONGLONG)chunk, total - done);
        std::vector<BYTE> zero(want, 0);
        IPortableDeviceValues* r = newValues(WPD_COMMAND_MTP_EXT_READ_DATA);
        r->SetStringValue(WPD_PROPERTY_MTP_EXT_TRANSFER_CONTEXT, ctx);
        r->SetUnsignedIntegerValue(WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_TO_READ, want);
        r->SetBufferValue(WPD_PROPERTY_MTP_EXT_TRANSFER_DATA, zero.data(), want);
        IPortableDeviceValues* rr = send(dev, r, "read data");
        rel(r);
        if (!rr) break;
        BYTE* buf = nullptr; DWORD cb = 0, got = 0;
        rr->GetBufferValue(WPD_PROPERTY_MTP_EXT_TRANSFER_DATA, &buf, &cb);
        rr->GetUnsignedIntegerValue(WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_READ, &got);
        bool kept = true;
        if (buf) {
            DWORD n = (DWORD)min((ULONGLONG)min(cb, got ? got : cb), total - done);
            kept = put(buf, n);
            if (kept) done += n;
            CoTaskMemFree(buf);
        }
        rel(rr);
        if (got == 0 || !kept) break;
    }
    DWORD rc = endTransfer(dev, ctx);
    CoTaskMemFree(ctx);
    return done == total ? rc : 0;
}
static DWORD mtpRead(IPortableDevice* dev, DWORD op, const std::vector<DWORD>& params, ULONGLONG exact, ULONGLONG limit,
                     std::vector<BYTE>& outData) {
    outData.clear();
    ULONGLONG done = 0;
    return mtpRead(dev, op, params, exact, limit,
                   [&](const BYTE* p, DWORD n) { outData.insert(outData.end(), p, p + n); return true; }, done);
}

// One MTP operation without a data phase (only the live action is allowed).
static DWORD mtpNoData(IPortableDevice* dev, DWORD op, const std::vector<DWORD>& params) {
    gate(op, false, params.size());
    IPortableDeviceValues* v = newValues(WPD_COMMAND_MTP_EXT_EXECUTE_COMMAND_WITHOUT_DATA_PHASE);
    if (FAILED(v->SetUnsignedIntegerValue(WPD_PROPERTY_MTP_EXT_OPERATION_CODE, op))) { rel(v); throw std::runtime_error("operation code"); }
    setParams(v, params);
    IPortableDeviceValues* result = send(dev, v, "action");
    rel(v);
    DWORD rc = 0;
    if (result) result->GetUnsignedIntegerValue(WPD_PROPERTY_MTP_EXT_RESPONSE_CODE, &rc);
    rel(result);
    return rc;
}

static std::wstring lower(std::wstring s) { for (auto& c : s) c = (wchar_t)towlower(c); return s; }

static std::vector<std::wstring> listDevices() {
    std::vector<std::wstring> ids;
    IPortableDeviceManager* mgr = nullptr;
    if (!ok(CoCreateInstance(CLSID_PortableDeviceManager, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&mgr)), "device manager"))
        return ids;
    mgr->RefreshDeviceList();
    DWORD n = 0;
    mgr->GetDevices(nullptr, &n);
    std::vector<PWSTR> raw(n ? n : 1, nullptr);
    if (n && SUCCEEDED(mgr->GetDevices(raw.data(), &n))) {
        for (DWORD i = 0; i < n; i++) { ids.push_back(raw[i]); CoTaskMemFree(raw[i]); }
    }
    rel(mgr);
    return ids;
}


static std::wstring owner;
static bool match(const wchar_t *s){return !owner.empty() && s && !_wcsicmp(s,owner.c_str());}
static bool bindOwner(){
    wchar_t path[256]={};
    DWORD n=GetEnvironmentVariableW(L"CAMERA_USB_ID",path,256);
    if(!n || n>=256)return false;
    auto id=lower(path);
    const std::wstring head=DEV_HEAD,tail=DEV_TAIL;
    if(id.size()<head.size()+4+tail.size() || id.compare(0,head.size(),head) || id.compare(id.size()-tail.size(),tail.size(),tail))return false;
    auto serial=id.substr(head.size(),id.size()-head.size()-tail.size());
    if(serial.size()>48 || serial.find_first_not_of(L"abcdefghijklmnopqrstuvwxyz0123456789_-")!=std::wstring::npos)return false;
    owner=id;return true;
}

static IPortableDevice* openCamera() {
    std::wstring pick;
    for (auto& id : listDevices()) {
        std::wstring l = lower(id);
        if (match(id.c_str())) { if (!pick.empty()) { fprintf(stderr,"Multiple matching cameras.\n"); return nullptr; } pick = id; }
    }
    if (pick.empty()) {
        fprintf(stderr, "No unique matching WPD camera.\n");
        return nullptr;
    }
    IPortableDeviceValues* client = nullptr;
    CoCreateInstance(CLSID_PortableDeviceValues, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&client));
    if (!client) return nullptr;
    client->SetStringValue(WPD_CLIENT_NAME, L"Camera USB v1");
    client->SetUnsignedIntegerValue(WPD_CLIENT_MAJOR_VERSION, 1);
    client->SetUnsignedIntegerValue(WPD_CLIENT_MINOR_VERSION, 0);
    client->SetUnsignedIntegerValue(WPD_CLIENT_REVISION, 0);
    client->SetUnsignedIntegerValue(WPD_CLIENT_SECURITY_QUALITY_OF_SERVICE, SECURITY_IMPERSONATION);
    // WPD refuses every MTP extension command on a GENERIC_READ-only open (0x80070005, seen on the
    // camera), so the open asks for read and write. That is also WPD's default, set here
    // explicitly. Only the read operations and the live action in ALLOWED (above) are ever sent.
    client->SetUnsignedIntegerValue(WPD_CLIENT_DESIRED_ACCESS, GENERIC_READ | GENERIC_WRITE);
    IPortableDevice* dev = nullptr;
    CoCreateInstance(CLSID_PortableDeviceFTM, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&dev));
    if (!dev) { rel(client); return nullptr; }
    HRESULT hr = dev->Open(pick.c_str(), client);
    rel(client);
    if (!ok(hr, "open camera")) { rel(dev); return nullptr; }
    return dev;
}


#include <io.h>
#include <fcntl.h>

#include <wrl/client.h>
using Microsoft::WRL::ComPtr;
using std::wstring;

#include <set>
#include <sstream>
#include <iostream>
#include <fstream>
#include <stdexcept>
#define CHECK(x) do{if(!ok((x),#x))throw std::runtime_error(#x);}while(0)
static void need(bool v){if(!v)throw std::runtime_error("incomplete or ambiguous WPD result");}
static void need(bool v,const char* why){if(!v)throw std::runtime_error(why);}
static constexpr DWORD MAGIC=0x314c5045;
static bool allowAction(DWORD w){
 const DWORD op=w&255, a=w>>8, sid=a&65535, value=a>>16;
 switch(op){
 case 1:return a<=1;                      // Connect: arg bit 0 = body shutter keys live
 case 3:case 4:case 5:return a==0;        // Shoot once, Hand back, Recover (op 2 retired in protocol 2)
 case 6:case 7:return allowedKey(a);
 case 8:case 9:return a<=10 && a!=5;
 case 10:return allowedRead(a);
 case 11:return allowedWrite(sid,value);
 case 12:return allowedMode(a);
 case 13:return a==0;
 default:return false;
 }
}
static DWORD act(IPortableDevice* d,DWORD which,DWORD token,DWORD generation,DWORD seq){
 need(allowAction(which) && token && generation);
 return mtpNoData(d,0x94bd,{MAGIC,which,token,generation,seq});
}
static std::string utf8(wstring s){
 int len=WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,s.c_str(),(int)s.size(),nullptr,0,nullptr,nullptr);
 need(len>0);std::string out(len,' ');
 need(WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,s.c_str(),(int)s.size(),&out[0],len,nullptr,nullptr)==len);return out;
}
// --- Direct MTP card list and copy ---------------------------------------------------------------
// Datasets are little-endian, offsets from the PTP/MTP standard. ObjectInfo +4 format, +8 size, +38 parent
// and +52 file name were read back on the E-P7. StorageInfo +4 access and +14
// free space are standard and not yet seen on this camera; a wrong value fails the helper's checks, safely.
static DWORD u32(const std::vector<BYTE>& d,size_t o){need(o+4<=d.size());return d[o]|d[o+1]<<8|d[o+2]<<16|(DWORD)d[o+3]<<24;}
static WORD u16(const std::vector<BYTE>& d,size_t o){need(o+2<=d.size());return (WORD)(d[o]|d[o+1]<<8);}
static ULONGLONG u64(const std::vector<BYTE>& d,size_t o){return u32(d,o)|(ULONGLONG)u32(d,o+4)<<32;}
static std::vector<DWORD> u32array(const std::vector<BYTE>& d,size_t most){
 DWORD n=u32(d,0);need(n<=most&&d.size()==4+4*(size_t)n,"bad MTP array");
 std::vector<DWORD> v;for(DWORD i=0;i<n;i++)v.push_back(u32(d,4+4*(size_t)i));return v;
}
struct object{DWORD handle=0,format=0,parent=0;ULONGLONG size=0;wstring name;std::string date;};
static void parsePtpString(const std::vector<BYTE>& b,size_t& pos,wstring& out){
 out.clear();
 need(pos<b.size(),"short ObjectInfo string");
 size_t n=b[pos++];
 if(n==0)return;
 need(pos+2*n<=b.size()&&u16(b,pos+2*(n-1))==0,"bad ObjectInfo string");
 for(size_t k=0;k+1<n;k++){
  wchar_t c=(wchar_t)u16(b,pos+2*k);
  need(c>=0x20&&c!=0x7f,"bad character in ObjectInfo string");
  out+=c;
 }
 pos+=2*n;
}
static std::string encDatePart(const wstring& w){
 if(w.empty())return "";
 std::string s=utf8(w),out;
 for(unsigned char c:s){
  if(c<=0x20||c>=0x7f||c=='%'||c=='|'){char t[4];snprintf(t,sizeof t,"%%%02X",c);out+=t;}
  else out+=(char)c;
 }
 return out;
}
static std::string formatDates(const wstring& cap,const wstring& mod){
 if(cap.empty()&&mod.empty())return "-";
 return encDatePart(cap)+"|"+encDatePart(mod);
}
static object parseInfo(const std::vector<BYTE>& b){
 object o;o.format=u16(b,4);DWORD size=u32(b,8);o.parent=u32(b,38);
 need(size!=0xffffffff,"object of 4 GiB or more");o.size=size;
 need(b.size()>52,"short ObjectInfo");size_t n=b[52];
 need(n>=2&&53+2*n<=b.size()&&u16(b,53+2*(n-1))==0,"bad ObjectInfo file name");
 for(size_t k=0;k+1<n;k++){
  wchar_t c=(wchar_t)u16(b,53+2*k);
  need(c>=0x20&&c!=0x7f&&c!=L'/'&&c!=L'\\',"bad character in file name");o.name+=c;
 }
 need(o.name!=L"."&&o.name!=L"..","bad file name");
 size_t pos=53+2*n;
 wstring cap,mod;
 parsePtpString(b,pos,cap);
 parsePtpString(b,pos,mod);
 o.date=formatDates(cap,mod);
 return o;
}
struct storage{DWORD access=99;ULONGLONG free=0;};
static storage parseStorage(const std::vector<BYTE>& b){
 need(b.size()>=26,"short StorageInfo");   // type, filesystem, access, capacity, free bytes, free objects
 storage s;s.access=u16(b,4);s.free=u64(b,14);return s;
}
// One OBJ2 line per handle: handle, format, ObjectInfo size, parent handle (hex except size), date token, name.
static std::string objLine(const object& o){
 char t[64];snprintf(t,sizeof t,"OBJ2 %08lx %04lx %llu %08lx ",(unsigned long)o.handle,(unsigned long)o.format,o.size,(unsigned long)o.parent);
 return std::string(t)+o.date+" "+utf8(o.name);
}
static DWORD lastStorage=0;
static std::set<DWORD> lastHandles;     // handles from the last L or H
static std::map<DWORD,object> listed;   // verified ObjectInfo entries in lastHandles; G/V may only touch these
static void clearListing(){lastStorage=0;lastHandles.clear();listed.clear();}

static void queryHandles(IPortableDevice* d,DWORD& sid,storage& s,std::vector<DWORD>& hs,std::set<DWORD>& hset){
 std::vector<BYTE> b;
 need(mtpRead(d,0x1004,{},0,4+4*16,b)==0x2001,"GetStorageIDs failed");
 auto ids=u32array(b,16);need(ids.size()==1,"need a single card");
 sid=ids[0];
 need(mtpRead(d,0x1005,{sid},0,4096,b)==0x2001,"GetStorageInfo failed");
 s=parseStorage(b);
 need(mtpRead(d,0x1007,{sid,0,0},0,4+4*65536ull,b)==0x2001,"GetObjectHandles failed");
 hs=u32array(b,65536);
 hset.clear();
 for(DWORD h:hs){need(h&&h!=0xffffffff&&!hset.count(h),"bad or repeated handle");hset.insert(h);}
}

// L: GetStorageIDs, GetStorageInfo, GetObjectHandles(storage, all formats, all folders), GetObjectInfo each.
static void list(IPortableDevice* d){
 clearListing();
 DWORD sid=0;storage s;std::vector<DWORD> hs;std::set<DWORD> hset;
 queryHandles(d,sid,s,hs,hset);
 std::map<DWORD,object> found;
 std::vector<std::string> lines;
 for(DWORD h:hs){
  std::vector<BYTE> info;
  need(mtpRead(d,0x1008,{h},0,4096,info)==0x2001,"GetObjectInfo failed");
  object o=parseInfo(info);o.handle=h;
  lines.push_back(objLine(o));found[h]=o;
 }
 printf("STORE %llu %lu %08lx\n",s.free,(unsigned long)s.access,(unsigned long)sid);
 for(auto& line:lines)puts(line.c_str());
 lastStorage=sid;lastHandles.swap(hset);listed.swap(found);
}

// H: GetStorageIDs, GetStorageInfo, GetObjectHandles only. Evicts removed handles from listed.
static void handles(IPortableDevice* d){
 DWORD sid=0;storage s;std::vector<DWORD> hs;std::set<DWORD> hset;
 queryHandles(d,sid,s,hs,hset);
 if(sid!=lastStorage)listed.clear();
 else{
  for(auto it=listed.begin();it!=listed.end();){
   if(!hset.count(it->first))it=listed.erase(it);
   else ++it;
  }
 }
 lastStorage=sid;lastHandles.swap(hset);
 printf("STORE %llu %lu %08lx\n",s.free,(unsigned long)s.access,(unsigned long)sid);
 printf("HANDLES %zu\n",hs.size());
 for(size_t i=0;i<hs.size();i+=64){
  printf("H");
  for(size_t j=i;j<hs.size()&&j<i+64;++j)printf(" %08lx",(unsigned long)hs[j]);
  puts("");
 }
}

// O h1 [h2 ...]: GetObjectInfo for specific handles in lastHandles; updates listed atomically.
static void objectInfos(IPortableDevice* d,const std::vector<DWORD>& req){
 need(lastStorage!=0&&!req.empty()&&req.size()<=65536,"no active handle set or empty O request");
 std::vector<std::string> lines;
 std::map<DWORD,object> batch;
 for(DWORD h:req){
  need(lastHandles.count(h)&&!batch.count(h),"handle not in the last handle set");
  std::vector<BYTE> info;
  need(mtpRead(d,0x1008,{h},0,4096,info)==0x2001,"GetObjectInfo failed");
  object o=parseInfo(info);o.handle=h;
  lines.push_back(objLine(o));batch[h]=o;
 }
 for(auto& kv:batch)listed[kv.first]=kv.second;
 for(auto& line:lines)puts(line.c_str());
}

// Streams a copy through SHA-256 and checks the byte count and, for a JPEG, the FFD8 start and FFD9 end.
struct copyCheck{
 ULONGLONG want,got=0;BYTE head[2]={},tail[2]={};
 BCRYPT_ALG_HANDLE alg=nullptr;BCRYPT_HASH_HANDLE hash=nullptr;
 explicit copyCheck(ULONGLONG w):want(w){
  need(BCryptOpenAlgorithmProvider(&alg,BCRYPT_SHA256_ALGORITHM,nullptr,0)==0&&BCryptCreateHash(alg,&hash,nullptr,0,nullptr,0,0)==0,"SHA-256 unavailable");
 }
 ~copyCheck(){if(hash)BCryptDestroyHash(hash);if(alg)BCryptCloseAlgorithmProvider(alg,0);}
 void add(const BYTE* p,DWORD n){
  for(DWORD i=0;i<n;i++){if(got+i<2)head[got+i]=p[i];tail[0]=tail[1];tail[1]=p[i];}
  got+=n;need(BCryptHashData(hash,(PUCHAR)p,n,0)==0,"SHA-256 failed");
 }
 bool ok(bool jpeg)const{return got==want&&(!jpeg||(got>=4&&head[0]==0xff&&head[1]==0xd8&&tail[0]==0xff&&tail[1]==0xd9));}
 std::string hex(){
  BYTE d[32];need(BCryptFinishHash(hash,d,32,0)==0,"SHA-256 failed");
  char t[65];for(int i=0;i<32;i++)snprintf(t+2*i,3,"%02x",d[i]);return std::string(t,64);
 }
};

// G handle size (saveFile=true) and V handle size (saveFile=false, hash-only):
// GetObject for one listed file. The size and ObjectInfo (including dates) must equal the listing and a fresh
// GetObjectInfo; the camera must announce and send exactly that many bytes.
static void transfer(IPortableDevice* d,DWORD h,ULONGLONG size,bool saveFile){
 auto it=listed.find(h);need(it!=listed.end()&&lastHandles.count(h),"handle not in the last list");
 const object o=it->second;
 need(o.format!=0x3001&&o.size==size&&size>0&&size<=0x40000000,"size differs from the list");
 std::vector<BYTE> info;need(mtpRead(d,0x1008,{h},0,4096,info)==0x2001,"GetObjectInfo failed");
 object now=parseInfo(info);
 need(now.format==o.format&&now.size==size&&now.parent==o.parent&&now.name==o.name&&now.date==o.date,"ObjectInfo changed since the list");
 copyCheck c(size);
 ULONGLONG done=0;
 DWORD rc=0;
 if(saveFile){
  std::ofstream out("received.bin",std::ios::binary|std::ios::trunc);
  rc=mtpRead(d,0x1009,{h},size,size,[&](const BYTE* p,DWORD n){c.add(p,n);out.write((const char*)p,n);return out.good();},done);
  out.close();
  need(rc==0x2001&&out.good()&&done==size,"GetObject incomplete");
 }else{
  rc=mtpRead(d,0x1009,{h},size,size,[&](const BYTE* p,DWORD n){c.add(p,n);return true;},done);
  need(rc==0x2001&&done==size,"GetObject incomplete");
 }
 need(c.ok(o.format==0x3801),"copy size or JPEG start/end markers wrong");
 printf("%s %08lx %llu %s\n",saveFile?"GOT":"HASH",(unsigned long)h,done,c.hex().c_str());
}
static void get(IPortableDevice* d,DWORD h,ULONGLONG size){transfer(d,h,size,true);}
static void verifyObject(IPortableDevice* d,DWORD h,ULONGLONG size){transfer(d,h,size,false);}

// --selftest: offline only, no device. Parsing, copy checks and the allowlist, including that a refused
// operation is never handed to WPD.
static int selftest(){
 int cases=0;
 auto expect=[&](bool v,const std::string& what){printf("%s %s\n",v?"pass":"FAIL",what.c_str());cases++;if(!v)throw std::runtime_error(what);};
 auto throws=[](const std::function<void()>& f){try{f();}catch(const std::exception&){return true;}return false;};
 auto info=[](WORD fmt,DWORD size,DWORD parent,const std::wstring& name,int nameCount,
              const std::wstring& cap=L"",const std::wstring& mod=L""){
  std::vector<BYTE> b(52,0);
  auto put16=[&](size_t o,WORD v){b[o]=(BYTE)v;b[o+1]=(BYTE)(v>>8);};
  auto put32=[&](size_t o,DWORD v){for(int i=0;i<4;i++)b[o+i]=(BYTE)(v>>(8*i));};
  auto putStr=[&](const std::wstring& s){
   if(s.empty()){b.push_back(0);return;}
   b.push_back((BYTE)(s.size()+1));
   for(wchar_t c:s){b.push_back((BYTE)c);b.push_back((BYTE)(c>>8));}
   b.push_back(0);b.push_back(0);
  };
  put32(0,0x00010001);put16(4,fmt);put32(8,size);put32(38,parent);
  b.push_back((BYTE)(nameCount>=0?nameCount:(int)name.size()+1));
  for(wchar_t c:name){b.push_back((BYTE)c);b.push_back((BYTE)(c>>8));}
  b.push_back(0);b.push_back(0);   // terminating null
  putStr(cap);putStr(mod);b.push_back(0);   // capture date, modification date, empty keywords
  return b;
 };
 try{
  object o=parseInfo(info(0x3801,9145976,2,L"PC150004.JPG",-1));o.handle=6;
  expect(objLine(o)=="OBJ2 00000006 3801 9145976 00000002 - PC150004.JPG","ObjectInfo of the 15 Dec photo (handle 6)");
  object od=parseInfo(info(0x3801,5637109,2,L"PC170001.JPG",-1,L"20261217T231015",L"20261217T231016"));od.handle=7;
  expect(objLine(od)=="OBJ2 00000007 3801 5637109 00000002 20261217T231015|20261217T231016 PC170001.JPG","ObjectInfo with capture and modification dates");
  object os=parseInfo(info(0x3801,100,2,L"S.JPG",-1,L"2026 12|17",L""));os.handle=8;
  expect(os.date=="2026%2012%7C17|","ObjectInfo date token escapes spaces and pipes");
  object f=parseInfo(info(0x3001,0,1,L"100OLYMP",-1));f.handle=2;
  expect(objLine(f)=="OBJ2 00000002 3001 0 00000001 - 100OLYMP","ObjectInfo of the 100OLYMP folder");
  auto good=info(0x3801,10,2,L"A.JPG",-1);
  expect(throws([&]{parseInfo(std::vector<BYTE>(good.begin(),good.begin()+50));}),"short ObjectInfo refused");
  expect(throws([&]{parseInfo(std::vector<BYTE>(good.begin(),good.end()-3));}),"ObjectInfo missing date fields refused");
  auto baddate=info(0x3801,10,2,L"A.JPG",-1,L"20261217",L"");
  baddate.resize(baddate.size()-4);
  expect(throws([&]{parseInfo(baddate);}),"truncated ObjectInfo date string refused");
  expect(throws([&]{parseInfo(info(0x3801,10,2,L"A.JPG",40));}),"file name count past the end refused");
  auto unterminated=good;unterminated[53+2*5]='X';
  expect(throws([&]{parseInfo(unterminated);}),"file name without its null refused");
  expect(throws([&]{parseInfo(info(0x3801,10,2,L"A/B.JPG",-1));}),"file name with / refused");
  expect(throws([&]{parseInfo(info(0x3801,10,2,L"..",-1));}),"file name .. refused");
  expect(throws([&]{parseInfo(info(0x3801,10,2,L"A\tB",-1));}),"file name with a control character refused");
  expect(throws([&]{parseInfo(info(0x3801,0xffffffff,2,L"BIG.MOV",-1));}),"size 0xFFFFFFFF refused");
  std::vector<BYTE> arr={2,0,0,0,1,0,0,0,6,0,0,0};
  expect(u32array(arr,16)==std::vector<DWORD>{1,6},"handle array");
  arr.push_back(0);expect(throws([&]{u32array(arr,16);}),"handle array with a stray byte refused");
  std::vector<BYTE> many={17,0,0,0};many.resize(4+17*4,1);
  expect(throws([&]{u32array(many,16);}),"handle array over its limit refused");
  std::vector<BYTE> st(26,0);st[4]=0;for(int i=0;i<8;i++)st[14+i]=(BYTE)(29651369984ull>>(8*i));
  auto s=parseStorage(st);expect(s.access==0&&s.free==29651369984ull,"StorageInfo access and free space");
  expect(throws([&]{parseStorage(std::vector<BYTE>(25,0));}),"short StorageInfo refused");
  auto run=[](const std::vector<BYTE>& data,ULONGLONG want,bool jpeg){copyCheck c(want);c.add(data.data(),(DWORD)data.size());return c.ok(jpeg);};
  std::vector<BYTE> jpg={0xff,0xd8,0xff,0xe1,1,2,3,0xff,0xd9};
  expect(run(jpg,jpg.size(),true),"complete JPEG copy");
  expect(!run(std::vector<BYTE>(jpg.begin(),jpg.end()-1),jpg.size(),true),"size mismatch refused");
  expect(!run(std::vector<BYTE>(jpg.begin(),jpg.end()-2),jpg.size()-2,true),"truncated JPEG without FFD9 refused");
  std::vector<BYTE> nohead(jpg);nohead[1]=0;
  expect(!run(nohead,nohead.size(),true),"JPEG without FFD8 refused");
  expect(run(nohead,nohead.size(),false),"non-JPEG copy needs only the size");
  copyCheck abc(3);abc.add((const BYTE*)"abc",3);
  expect(abc.hex()=="ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad","SHA-256 of abc");
  unsigned long before=sends;
  expect(throws([&]{get(nullptr,6,9145976);})&&sends==before,"copy of a handle outside the last list refused, nothing sent");
  expect(throws([&]{verifyObject(nullptr,6,9145976);})&&sends==before,"verify of a handle outside the last list refused, nothing sent");
  expect(throws([&]{objectInfos(nullptr,{6});})&&sends==before,"object info outside active handle set refused, nothing sent");
  // Independent oracle for both base request shapes. The separate five-word
  // 94bc screen path below is guarded by screenAllowed before WPD allocation.
  for (DWORD op=0;op<=0xffff;++op) for(size_t n=0;n<=6;++n) {
   const bool read=(op==0x1004 && n==0) || (op==0x1007 && n==3) ||
     ((op==0x1005 || op==0x1008 || op==0x1009 || op==0x94bc) && n==1);
   need(operationListed(op,true,n)==read && operationListed(op,false,n)==(op==0x94bd && n==5));
  }
  expect(!operationListed(0x10000u+0x94bdu,false,5) && sends==before,"all 65536 base opcodes checked in both phases");
  auto refused=[&](DWORD op){
   for(bool dataIn:{true,false})for(size_t n:{0,1,2,3,4,5,6}){
    unsigned long was=sends;std::vector<DWORD> p(n,0);std::vector<BYTE> b;
    bool threw=throws([&]{if(dataIn)mtpRead(nullptr,op,p,0,0x10000,b);else mtpNoData(nullptr,op,p);});
    if(!threw||sends!=was)return false;
   }
   return true;
  };
  const struct{DWORD op;const char* name;} forbidden[]={
   {0x100b,"DeleteObject"},{0x100c,"SendObjectInfo"},{0x100d,"SendObject"},{0x100f,"FormatStore"},
   {0x1001,"GetDeviceInfo"},{0x1002,"OpenSession"},{0x1003,"CloseSession"},{0x1006,"GetNumObjects"},
   {0x100a,"GetThumb"},{0x100e,"InitiateCapture"},{0x1010,"ResetDevice"},{0x1011,"SelfTest"},
   {0x1012,"SetObjectProtection"},{0x1013,"PowerDown"},{0x1016,"SetDevicePropValue"},{0x1017,"ResetDevicePropValue"},
   {0x1019,"MoveObject"},{0x101a,"CopyObject"},{0x101b,"GetPartialObject"},{0x101c,"InitiateOpenCapture"},
   {0x9804,"SetObjectPropValue"},{0x9806,"SetObjectPropList"},{0x9808,"SendObjectPropList"},{0x9811,"SetObjectReferences"},
   {0x94b5,"console"},{0x94b6,"console"},{0x94be,"unknown"},{0x0000,"unknown"},{0xffff,"unknown"}};
  for (DWORD off=0; off<256; ++off) {
    const bool ok=off<2 || off==30 || off==31 || off==60 || off==61;
    need(screenAllowed(0x94bc,{MAGIC,0x5343000e,3,off,153616},153616)==ok);
  }
  need(!screenAllowed(0x94bc,{MAGIC,0x5343000e,3,0xffffffffu,153616},153616));
  need(screenAllowed(0x94bc,{MAGIC,0x53430007,3,0,12},12) && screenAllowed(0x94bc,{MAGIC,0x53430007,3,0,984},984));
  need(!screenAllowed(0x94bc,{MAGIC,0x53430007,3,4,984},984) && !screenAllowed(0x94bc,{MAGIC,0x53430007,3,0,988},988) && !screenAllowed(0x94bc,{MAGIC,0x53430006,3,0,984},984));
  need(screenAllowed(0x94bc,{MAGIC,0x5343000f,3,0,4},4));
  need(!screenAllowed(0x94bc,{MAGIC,0x5343000f,3,1,4},4));
  need(!screenAllowed(0x94bc,{MAGIC,0x5343000f,3,0,8},8));
  need(!screenAllowed(0x94bc,{MAGIC,0x5343000f,0,0,4},4));
  need(screenAllowed(0x94bc,{MAGIC,0x53430010,3,0,128},128));
  need(!screenAllowed(0x94bc,{MAGIC,0x53430010,3,0,4},4));
  need(!screenAllowed(0x94bc,{MAGIC,0x53430010,3,4,128},128));
  need(!screenAllowed(0x94bc,{MAGIC,0x53430010,0,0,128},128));
  need(screenAllowed(0x94bc,{MAGIC,0x53430011,3,0,256},256));
  need(!screenAllowed(0x94bc,{MAGIC,0x53430011,3,0,128},128));
  need(!screenAllowed(0x94bc,{MAGIC,0x53430011,3,4,256},256));
  need(!screenAllowed(0x94bc,{MAGIC,0x53430012,3,0,128},128));
  expect(allowAction(1) && allowAction(1+(1<<8)) && !allowAction(1+(2<<8)) && !allowAction(2) &&
         allowAction(3) && allowAction(4) && allowAction(5) && !allowAction(3+(1<<8)),
         "protocol 2 actions: Connect arg bit 0 allowed, op 2 retired");
  need(screenAllowed(0x94bc,{MAGIC,0x5343000e,3,0,153616},153616));
  need(screenAllowed(0x94bc,{MAGIC,0x5343000e,3,1,153616},153616));
  need(!screenAllowed(0x94bc,{MAGIC,0x5343000e,3,2,153616},153616));
  need(!screenAllowed(0x94bc,{MAGIC,0x5343000e,3,1,153612},153612));
  need(!screenAllowed(0x94bc,{MAGIC,0x53430000,3,1,8},8));
  need(!screenAllowed(0x94bc,{MAGIC,0x5343000e,0,0,153616},153616));
  need(!screenAllowed(0x94bc,{MAGIC,0x5343000e,3,4,153616},153616));
  need(!screenAllowed(0x94bc,{MAGIC,0x5343000e,3,0,153620},153620));
  need(!screenAllowed(0x94bc,{MAGIC,0x5343000f,3,0,153616},153616));
  need(screenAllowed(0x94bc,{MAGIC,0x53430000,3,0,8},8));
  for(const auto& v:std::vector<std::vector<DWORD>>{{MAGIC,0x5343000e,3,0,8},{MAGIC,0x53430008,3,537600,8},{MAGIC,0x53430000,0,0,8}}){
   unsigned long was=sends;
   std::vector<BYTE> data;
   need(throws([&]{mtpRead(nullptr,0x94bc,v,8,8,data);}) && sends==was);
  }
  for(DWORD i=0;i<65536;i++){
   bool allowed=(i>=4&&i<=8)||i==0x89||i==0x100||i==0x1205||i==0x1208||i==0x1224;
   need(allowAction(6+(i<<8))==allowed && allowAction(7+(i<<8))==allowed);
   need(!allowAction(12+(i<<8)));
   need(!allowAction(11+(3281<<8)+((i&255)<<24)));
  }
  for (DWORD v=0;v<256;v++) for (DWORD k: {3UL,4UL,6UL}){
   need(allowAction(11+(k<<8)+(v<<24))==(v>=1 && v<=(k==3?4UL:k==4?43UL:25UL)));
  }
  need(!allowAction(12+(216<<8)) && !allowAction(10+(658<<8)) && !allowAction(11+(865<<8)+(1<<24)));
  for(auto& f2:forbidden){
   char t[80];snprintf(t,sizeof t,"refused %04lx %s, nothing sent",(unsigned long)f2.op,f2.name);
   expect(refused(f2.op),t);
  }
  // Try both paths with no device for the full firmware service range,
  // including update initiation, split transfer, mode, check, status and metadata.
  for(DWORD op=0x9117;op<=0x9125;++op){
   char label[80];snprintf(label,sizeof label,"refused %04lx firmware service, nothing sent",(unsigned long)op);
   expect(refused(op),label);
  }
  const struct{DWORD op;bool dataIn;size_t n;} wrongShape[]={{0x1009,false,1},{0x94bd,true,5},{0x1008,true,2},{0x1007,true,1},{0x94bc,true,0},{0x1004,false,0}};
  for(auto& w:wrongShape){
   unsigned long was=sends;std::vector<DWORD> p(w.n,0);std::vector<BYTE> b;
   bool threw=throws([&]{if(w.dataIn)mtpRead(nullptr,w.op,p,0,0x10000,b);else mtpNoData(nullptr,w.op,p);});
   char t[80];snprintf(t,sizeof t,"refused %04lx with the wrong phase or parameter count",(unsigned long)w.op);
   expect(threw&&sends==was,t);
  }
  for(auto& a:ALLOWED){
   char t[80];snprintf(t,sizeof t,"allowed %04lx %s",(unsigned long)a.op,a.name);
   expect(!throws([&]{gate(a.op,a.dataIn,a.params);}),t);
  }
  expect(sizeof ALLOWED/sizeof ALLOWED[0]==7&&sends==0,"allowlist has 7 entries and the self-test sent nothing");
 }catch(const std::exception& e){printf("selftest FAILED after %d cases: %s\n",cases,e.what());return 1;}
 printf("selftest passed %d cases\n",cases);return 0;
}

int main(int argc,char** argv){
 if(argc==2&&!strcmp(argv[1],"--profile")){puts(BODY_SHA);return 0;}
 if(argc==2&&!strcmp(argv[1],"--offline")){
  owner=L"mock"; if(!match(owner.c_str())||match((wstring(owner)+L"x").c_str())||match(nullptr)||utf8(L"/DCIM/01.JPG")!="/DCIM/01.JPG")return 2;
  puts("offline owner and path checks passed");return 0;
 }
 if(argc==2&&!strcmp(argv[1],"--selftest"))return selftest();
 if(argc!=2||strcmp(argv[1],"--pipe"))return 2;
 if(FAILED(CoInitializeEx(nullptr,COINIT_MULTITHREADED)))return 2;
 if(!bindOwner())return 2;
 auto d=openCamera();if(!d)return 2;
 std::string l;
 while(std::getline(std::cin,l)){
  std::istringstream in(l);char cmd=0;in>>cmd;
  try{
   if(cmd=='S'){
    std::vector<BYTE> data;DWORD rc=mtpRead(d,0x94bc,{MAGIC},224,224,data);
    printf("STATUS %08lx ",rc);for(auto x:data)printf("%02x",x);puts("");
    need(rc==0x2001&&data.size()==224);
   }else if(cmd=='X'){
    screenLine(in,[&](const std::vector<DWORD>& p) {
     std::vector<BYTE> data;
     const bool frame=p[1]==0x5343000e;
     const DWORD rc=mtpRead(d,0x94bc,p,frame?0:p[4],p[4],data);
     return std::make_pair(rc, std::move(data));
    });
   }else if(cmd=='A'){
    DWORD a,t,g,q;need(bool(in>>a>>t>>g>>q));DWORD rc=act(d,a,t,g,q);printf("ACTION %08lx\n",rc);need(rc==0x2001 || rc==0x2019);
   }else if(cmd=='L')list(d);
   else if(cmd=='H')handles(d);
   else if(cmd=='O'){
    std::vector<DWORD> req;DWORD h=0;
    while(in>>std::hex>>h)req.push_back(h);
    need(in.eof()&&!req.empty(),"bad O handle list");
    objectInfos(d,req);
   }else if(cmd=='G'){DWORD h=0;ULONGLONG size=0;need(bool(in>>std::hex>>h>>std::dec>>size));get(d,h,size);}
   else if(cmd=='V'){DWORD h=0;ULONGLONG size=0;need(bool(in>>std::hex>>h>>std::dec>>size));verifyObject(d,h,size);}
   else break;
   puts("OK");
  }catch(const std::exception& e){printf("ERROR %s\n",e.what());clearListing();}
  fflush(stdout);
 }
 d->Close();rel(d);CoUninitialize();return 0;
}

