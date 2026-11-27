#!/usr/bin/env python3
"""Host integration checks for the actual Washtastic board initialization.

Hardware ports are recording stubs; these checks do not prove physical RF or
power behavior. The production function/header are extracted, not reimplemented.
"""
import pathlib
import re
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


class WashtasticBoardTests(unittest.TestCase):
    def test_e22p_enable_is_high_before_radio_init_and_return_is_preserved(self):
        source = (ROOT / 'variants/promicro/target.cpp').read_text()
        matches = re.findall(r'bool radio_init\(\) \{.*?\n\}', source, re.DOTALL)
        self.assertEqual(len(matches), 1, 'radio_init extraction anchor drifted')
        harness = r'''
#include <iostream>
#include <string>
#include <vector>
#define P_LORA_EN 2
#define OUTPUT 1
#define HIGH 1
std::vector<std::string> events;
int Wire, SPI;
void pinMode(int pin, int mode) {
  events.push_back("mode:" + std::to_string(pin) + ":" + std::to_string(mode));
}
void digitalWrite(int pin, int value) {
  events.push_back("write:" + std::to_string(pin) + ":" + std::to_string(value));
}
struct Clock {
  void begin(int&) { events.push_back("rtc"); }
} rtc_clock;
struct Radio {
  bool result = true;
  bool std_init(int*) { events.push_back("radio"); return result; }
} radio;
'''
        harness += matches[0]
        harness += r'''
int main() {
  for (bool result : {true, false}) {
    events.clear();
    radio.result = result;
    if (radio_init() != result) return 2;
    for (const auto& event : events) std::cout << event << "\n";
  }
}
'''
        with tempfile.TemporaryDirectory(prefix='hermes-verify-washtastic-') as temp:
            path = pathlib.Path(temp)
            (path / 'test.cpp').write_text(harness)
            subprocess.run(['g++', '-std=c++17', str(path / 'test.cpp'), '-o', str(path / 'test')], check=True)
            result = subprocess.check_output([str(path / 'test')], text=True)
        self.assertEqual(result.splitlines(), ['rtc', 'mode:2:1', 'write:2:1', 'radio'] * 2)

    def test_variant_preserves_e22p_rxen_override(self):
        with tempfile.TemporaryDirectory(prefix='hermes-verify-washtastic-') as temp:
            path = pathlib.Path(temp)
            (path / 'WVariant.h').write_text('// No hardware types needed by this header.\n')
            output = subprocess.check_output([
                'g++', '-E', '-dM', '-x', 'c++', '-I', str(path),
                '-DRADIOLIB_NC=-1', '-DSX126X_RXEN=RADIOLIB_NC',
                '-include', str(ROOT / 'variants/promicro/variant.h'), '/dev/null',
            ], text=True, stderr=subprocess.PIPE)
        macros = dict(re.findall(r'^#define (\w+) (.*)$', output, re.MULTILINE))
        self.assertEqual(macros['SX126X_RXEN'], 'RADIOLIB_NC')
        self.assertEqual(macros['SX126X_POWER_EN'], '(21)')
        for name, value in {'NSS': 13, 'DIO_1': 11, 'RESET': 10, 'BUSY': 16,
                            'MISO': 15, 'SCLK': 12, 'MOSI': 14}.items():
            self.assertEqual(macros['P_LORA_' + name], f'({value})')


if __name__ == '__main__':
    unittest.main()
