// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#include <string>
#include <vector>
#include <cstdio>
#include <cstdint>
static const size_t ELK_BLEDOM_MAX_FRAMES = 32;
#include "parse.inc"
int fails=0;
void t(const char*in, const char*expect_err, size_t nframes){
  std::vector<std::vector<uint8_t>> o; const char*e=elk_bledom_parse_frames(in,o);
  bool ok = (expect_err==nullptr) ? (e==nullptr && o.size()==nframes) : (e!=nullptr && o.empty());
  printf("%s  [%s] -> %s, %zu frames\n", ok?"ok  ":"FAIL", in, e?e:"null", o.size()); if(!ok) fails++;
}
int main(){
  t("7E 04 04 01 00 01 FF 00 EF", nullptr, 1);
  t("7E0404010001FF00EF", nullptr, 1);
  t("7E 04 04 F0 00 01 FF 00 EF; 7E 07 05 03 FF 00 00 10 EF", nullptr, 2);
  t("7E 04 04 01 00 01 FF 00 EF\r\n", nullptr, 1);
  t("7E:04:04:01:00:01:FF:00:EF,", nullptr, 1);
  t("7E 04 04 01 00 01 FF 00 0E;7E 04 04 01 00 01 FF 00 EF", "x", 0);
  t("7E 04 04 01 00 01 FF 00 E;7E 04 04 01 00 01 FF 00 EF", "x", 0);
  t("0x7E04", "x", 0);
  t("7E 33 FF 00 00 00 FF 00 01; 7E 34 00 00 32 FF FF FF EF", nullptr, 2);
  t("7E 32 9F 00 22 2C FF FF 01", "x", 0);
  t("", "x", 0);
  t(";;", "x", 0);
  t("7E 04", "x", 0);
  std::string many; for(int i=0;i<33;i++) many+="7E0404010001FF00EF;";
  t(many.c_str(), "x", 0);
  std::string ok32; for(int i=0;i<32;i++) ok32+="7E0404010001FF00EF;";
  t(ok32.c_str(), nullptr, 32);
  std::string longf(200,'A'); t(longf.c_str(),"x",0);
  return fails;
}
