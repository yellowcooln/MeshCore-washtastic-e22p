"""Exercise actual board/repeater source with hardware-only recording ports."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


def function(source, signature):
    if source.count(signature) != 1:
        raise AssertionError(f"Expected one source anchor: {signature}")
    start = source.index(signature)
    opening = source.index("{", start)
    depth = 1
    end = opening + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end]


def compile_run(source, flags=()):
    with tempfile.TemporaryDirectory(prefix="hermes-verify-", dir=os.environ.get("TMPDIR")) as tmp:
        path = Path(tmp)
        (path / "test.cpp").write_text(source)
        command = ["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror", "-I", str(ROOT / "src"), *flags,
                   str(path / "test.cpp"), "-o", str(path / "test")]
        built = subprocess.run(command, capture_output=True, text=True)
        if built.returncode:
            raise AssertionError(f"Actual-source compile failed: {built.stdout}{built.stderr}")
        result = subprocess.run([str(path / "test")], cwd=path, capture_output=True, text=True)
        if result.returncode:
            raise AssertionError(f"Actual-source harness failed ({result.returncode}): {result.stdout}{result.stderr}")


class ProMicroRadioTests(unittest.TestCase):
    def radio_harness(self, enabled):
        actual = function((ROOT / "variants/promicro/target.cpp").read_text(), "bool radio_init()")
        return r'''
#include <cassert>
#include <vector>
std::vector<int> events;
const int Wire=0, SPI=1, OUTPUT=1, HIGH=1;
void pinMode(int pin, int mode) { assert(pin==2 && mode==OUTPUT); events.push_back(2); }
void digitalWrite(int pin, int value) { assert(pin==2 && value==HIGH); events.push_back(3); }
struct RTC { void begin(int wire) { assert(wire==Wire); events.push_back(1); } } rtc_clock;
struct Radio { bool result=true; bool std_init(const int* spi) { assert(spi==&SPI); events.push_back(4); return result; } } radio;
''' + ("#define P_LORA_EN 2\n" if enabled else "") + actual + r'''
int main() {
  for (bool expected : {true, false}) {
    events.clear(); radio.result=expected;
    assert(radio_init()==expected);
''' + ("assert(events==std::vector<int>({1,2,3,4}));" if enabled else "assert(events==std::vector<int>({1,4}));") + "\n}}\n"

    def test_washtastic_enable_is_high_before_radio_init(self):
        compile_run(self.radio_harness(True))

    def test_generic_promicro_retains_original_init(self):
        compile_run(self.radio_harness(False))

    def test_variant_accepts_washtastic_rxen_override(self):
        with tempfile.TemporaryDirectory(prefix="hermes-verify-", dir=os.environ.get("TMPDIR")) as tmp:
            path = Path(tmp)
            (path / "WVariant.h").write_text("")
            header = ROOT / "variants/promicro/variant.h"
            for flags, expected in [(["-DSX126X_RXEN=-1"], -1), ([], 2)]:
                source = f'#include "{header}"\nstatic_assert(SX126X_RXEN == {expected}, "RXEN override lost");\nint main() {{}}\n'
                compile_run(source, ["-I", str(path), *flags])


class BatteryAdvertRoutingTests(unittest.TestCase):
    def test_sender_preserves_full_text_and_rejects_oversize(self):
        source = (ROOT / "examples/simple_repeater/MyMesh.cpp").read_text()
        budget = function(source, "int MyMesh::maxBatteryInfoBodyLen()")
        sender = function(source, "bool MyMesh::sendBatteryInfoGroupText(")
        harness = r'''
#include <cassert>
#include <cstring>
#include <string>
#include <vector>
#include <cstdint>
#define MAX_PACKET_PAYLOAD 184
#define CIPHER_BLOCK_SIZE 16
#define PAYLOAD_TYPE_GRP_TXT 5
namespace mesh { struct Packet {}; }
class MyMesh {
public:
  struct { char node_name[64]="Test"; int path_hash_mode=2; } _prefs;
  bool batteryinfo_channel_ready=true, created=true;
  int batteryinfo_channel=1, sent=0;
  mesh::Packet packet;
  std::vector<uint8_t> data;
  struct Clock { uint32_t getCurrentTimeUnique() { return 12345; } } clock;
  Clock* getRTCClock() { return &clock; }
  mesh::Packet* createGroupDatagram(int type, int channel, const uint8_t* body, size_t len) {
    assert(type==PAYLOAD_TYPE_GRP_TXT && channel==1);
    data.assign(body,body+len); return created ? &packet : nullptr;
  }
  void sendFlood(mesh::Packet* p, int delay, int width) { assert(p==&packet && delay==23 && width==3); ++sent; }
  int maxBatteryInfoBodyLen() const;
  bool sendBatteryInfoGroupText(const char* body, size_t len, int delay);
};
''' + budget + "\n" + sender + r'''
int main() {
  MyMesh m;
  for (const char* name : {"Test", "A-longer-repeater-name"}) {
    strcpy(m._prefs.node_name,name);
    std::string body(m.maxBatteryInfoBodyLen(),'x');
    assert(m.sendBatteryInfoGroupText(body.data(),body.size(),23));
    assert(m.data[4]==0);
    std::string actual(m.data.begin()+5,m.data.end());
    assert(actual==std::string(name)+": "+body);
    uint32_t timestamp; memcpy(&timestamp,m.data.data(),4); assert(timestamp==12345);
    int before=m.sent;
    body.push_back('!');
    assert(!m.sendBatteryInfoGroupText(body.data(),body.size(),23));
    assert(m.sent==before);
    m.batteryinfo_channel_ready=false;
    assert(!m.sendBatteryInfoGroupText("x",1,23));
    m.batteryinfo_channel_ready=true; m.created=false;
    assert(!m.sendBatteryInfoGroupText("x",1,23));
    m.created=true;
  }
}
'''
        compile_run(harness)

    def test_only_successful_manual_and_scheduled_floods_report(self):
        source = (ROOT / "examples/simple_repeater/MyMesh.cpp").read_text()
        manual = function(source, "void MyMesh::sendSelfAdvertisement(")
        start = source.index("  if (next_flood_advert &&", source.index("void MyMesh::loop()"))
        end = source.index("  if (set_radio_at &&", start)
        scheduled = source[start:end]
        harness = r'''
#include <cassert>
#include <vector>
#include <cstdint>
#define MESH_DEBUG_PRINTLN(...) do {} while (0)
struct Packet {} packet;
namespace mesh { using Packet = ::Packet; }
class MyMesh {
public:
  struct { int path_hash_mode=2; } _prefs;
  int default_scope=7, next_flood_advert=0, next_local_advert=0;
  bool created=true;
  std::vector<int> events;
  mesh::Packet* createSelfAdvert() { return created ? &packet : nullptr; }
  void sendFloodScoped(int scope, mesh::Packet* p, int, int width) { assert(scope==7 && p==&packet && width==3); events.push_back(1); }
  void sendZeroHop(mesh::Packet* p, int=0) { assert(p==&packet); events.push_back(2); }
  void sendBatteryInfoAdvert(int) { events.push_back(3); }
  bool millisHasNowPassed(int value) { return value!=0; }
  void updateFloodAdvertTimer() {}
  void updateAdvertTimer() {}
  void sendSelfAdvertisement(int delay, bool flood);
  void scheduled() {
''' + scheduled + "\n}\n};\n" + manual + r'''
int main() {
  MyMesh m;
  for (bool created : {false,true}) for (bool flood : {false,true}) {
    m.created=created; m.events.clear(); m.sendSelfAdvertisement(23,flood);
    std::vector<int> expected;
    if (created) {
      expected.push_back(flood ? 1 : 2);
#ifdef ENABLE_BATTERY_INFO_ADVERT
      if (flood) expected.push_back(3);
#endif
    }
    assert(m.events==expected);
    m.events.clear(); m.next_flood_advert=flood; m.next_local_advert=!flood; m.scheduled();
    assert(m.events==expected);
  }
}
'''
        for flags in [[], ["-DENABLE_BATTERY_INFO_ADVERT=1"]]:
            compile_run(harness, flags)


if __name__ == "__main__":
    unittest.main()
