#pragma once
#include <sstream>
#include <cstdint>
#include <cstdio>
#include <utility>
#include <vector>
#include <stdexcept>
static constexpr DWORD FOCUS_BYTES=984;   // request 7 on U5e: the focus boxes. Older firmware: 12 bytes.
// Include after WPD declarations. Only this exact 94BC data-in parameter family.
static bool screenAllowed(DWORD op, const std::vector<DWORD>& p, ULONGLONG exact) {
    if(op!=0x94bc || p.size()!=5 || p[0]!=0x314c5045 || !p[2] || exact!=p[4]) return false;
    const DWORD id=p[1]-0x53430000, off=p[3], n=p[4];
    if(id==15) return !off && n==4;
    if(id==16) return !off && n==128;
    if(id==17) return !off && n==256;
    if(id==14) {
        // The PC offers Both and PC only at Auto, 15 or 30 fps.
        const DWORD rate=off>>1;
        return n==FRAME_MAX && allowedRate(rate) && (rate==0 || rate==15 || rate==30);
    }
    if(id==7 && n==FOCUS_BYTES) return !off;
    if(id<8) return !off && n==BODY_FIXED[id];
    return id<=13 && n>=4 && n<=CHUNK && !((n|off)&3) && off<=PIXELS-n;
}
// Optional single-owner adapter for a service sharing this helper's strict mtpRead.
// 'X id generation offset length' -> 'PIX <hex>' or 'BUSY 00002019' (OSD during save/exposure) plus owner's OK.
// Selector 14 accepts a 16-byte header with JPEG length 0 ("no new frame", success in protocol 2).
// The data-in gate must validate screenAllowed for every five-word 94BC.
template<class Reader>
static void screenLine(std::istream& in, Reader read) {
    std::vector<DWORD> p={0x314c5045,0,0,0,0};
    for(size_t j=1;j<5;++j) {
        std::string s;
        if(!(in>>s)||s.size()>10||s.find_first_not_of("0123456789")!=std::string::npos)
            throw std::invalid_argument("screen field");
        auto u=std::stoull(s);
        if(u>0xffffffffULL || (j==1&&u>17))throw std::invalid_argument("screen range");
        p[j]=static_cast<DWORD>(u);
    }
    std::string extra;
    if(in>>extra)throw std::invalid_argument("extra field");
    p[1]+=0x53430000;
    if(!screenAllowed(0x94bc,p,p[4]))throw std::invalid_argument("screen request");
    const auto res=read(p);
    const DWORD rc=res.first;
    const auto& data=res.second;
    const DWORD id=p[1]-0x53430000;
    if(id<=13 && rc==0x2019) {
        puts("BUSY 00002019");
        return;
    }
    if(rc!=0x2001)throw std::runtime_error("screen read failed");
    const bool okLen = (id==14)
        ? (data.size()==16 || (data.size()>=20 && data.size()<=FRAME_MAX))
        : (data.size()==p[4]);
    if(!okLen)throw std::runtime_error("short screen read");
    const char digits[]="0123456789abcdef";
    std::string line="PIX ";
    line.reserve(data.size()*2+5);
    for(auto b:data){line+=digits[b>>4];line+=digits[b&15];}
    puts(line.c_str());
}
