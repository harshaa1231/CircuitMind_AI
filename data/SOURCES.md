# data/SOURCES.md — provenance of every third-party input (never modified)

Downloaded 2026-11-24 with `curl` . sha256 of the file as stored here.

| File | Source URL | Licence / notes | sha256 |
|---|---|---|---|
| `datasheets/ATmega328P.pdf` (not redistributed: `scripts/fetch_inputs.sh`) | https://ww1.microchip.com/downloads/aemDocuments/documents/MCU08/ProductDocuments/DataSheets/ATmega48A-PA-88A-PA-168A-PA-328-P-DS-DS40002061B.pdf | Microchip DS40002061 **revision B** (newest at download; rev A also exists). 33,319,446 bytes | `b9b9d83cda56a95d999ea8d54fe5a540748ae9020e5e7ae19b913d384ba9320e` |
| `atdf/ATmega328P.atdf` | https://packs.download.microchip.com/Microchip.ATmega_DFP.3.6.299.atpack → `atdf/ATmega328P.atdf` | Microchip ATmega Device Family Pack **3.6.299** (latest in packs index.idx at download). Pack sha256 `9be3dea84cf018c52d5a7499d57f8b246d410d701f9703f028250d1d18db8123` | `f95d5ff9cb439618ab959f40a58e504147b363738642066212597ff28bede278` |
| `boards/real_uno_r3/board.pdf` | https://docs.arduino.cc/resources/schematics/A000066-schematics.pdf | Official Arduino UNO R3 schematic, CC BY-SA 4.0. Title block: **UNO-TH_Rev3e, 06/03/19**. Unmodified | `2c1041200352485393108e03c5117a07d4ea03954654485526c2c56cd01f7a42` |
| `boards/real_uno_r3/eagle/UNO-TH_Rev3e.zip` | https://content.arduino.cc/assets/UNO-TH_Rev3e.zip | Eagle design files, same revision (Rev3e) as the PDF → full-board ground truth (DEMO_BOARDS.md Board R). Contains `UNO-TH_Rev3e.sch` (sha256 `144619d5…10e0`) | `680cba4a0e6fb3a42ebc0d7055a1c924baabc19ebfd328e8da4454fa8fed7145` |

Not used: `https://www.arduino.cc/en/uploads/Main/arduino_Uno_Rev3-02-TH.zip` (older revision, 2012).
