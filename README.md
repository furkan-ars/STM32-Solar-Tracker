# STM32 Dual-Axis Solar Tracker

[English](#try-the-simulator) · [Türkçe](#türkçe)

Four light sensors guide a two-axis panel mount. An STM32F411CEU6 reads the sensors and controls the servos. A Python desktop app plots live readings, displays the estimated panel position and sends commands over USB CDC.

![Control station tracking simulated light in AUTO mode](docs/auto.png)

## Windows x64

Download **SolarTracker-Windows-x64** from a successful [Windows EXE run](https://github.com/furkan-ars/STM32-Solar-Tracker/actions/workflows/windows.yml). Extract the ZIP. Open `SolarTracker.exe` for the control station or run `./SolarTracker.exe --demo` from PowerShell for an in-memory STM32 simulation. The CI test runs the packaged program with `--automated` and captures three views. It does not validate a physical board.

## Try the simulator

Use Python 3.12 or 3.13 on macOS. The simulator creates a virtual serial port and runs the desktop app against synthetic telemetry. No board is required.

```sh
cd desktop
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python mock_stm32_live_test.py
```

Switch to **REMOTE** and drag the pan and tilt sliders. Watch the traces follow the new targets. **STOP** pauses motion commands. Use **Resume** to return to automatic tracking.

| Mode | Input |
| --- | --- |
| AUTO | Light imbalance across four LDRs |
| LOCAL | Two joystick axes on the board |
| REMOTE | Desktop angle commands |
| STOP | Holds the current targets |

## Hardware and firmware

[Schematic PDF](hardware/schematic.pdf) · [PNG preview](hardware/schematic.png)

KiCad 10 ERC returned zero errors and warnings with the project settings. This does not verify physical wiring.

After installing the desktop dependencies, use Start.command or Start.bat in desktop for the dashboard and Demo.command or Demo.bat for the simulator.

1. Open [the schematic](hardware/stm32_solar_tracker.kicad_sch) in KiCad 10 with the adjacent symbol library. See the [parts list](hardware/BOM_stm32_solar_tracker.csv).
2. Import [firmware](firmware) as an existing STM32CubeIDE project and build SolarTracker_F411. The CubeMX project targets STM32CubeF4 v1.28.3.
3. With a programmed board attached, run `python solar_tracker_gui.py` from the activated desktop environment. Select its USB CDC port and check PING.

The [firmware protocol](firmware/Core/Inc/protocol.h) and [Python client](desktop/solar_tracker_app/protocol.py) use CRC-16/CCITT-FALSE. Telemetry has a 24-byte payload. The panel view estimates servo position from commands. Test results here cover simulated traffic only.

## Tests

Run from the same desktop environment. Screenshots are written to the ignored artifacts directory.

```sh
export QT_QPA_PLATFORM=offscreen
python test_solar_tracker_v60.py
python mock_stm32_live_test.py --automated
```

## Türkçe

STM32F411CEU6, dört ışık sensöründen gelen verilerle paneli yatay ve dikey eksende yönlendirir. Masaüstü uygulaması sensör verilerini ve hedef açıları gösterir. Üç boyutlu görünüm, komutlardan hesaplanan tahmini konumu gösterir.

Mac’te kart olmadan denemek için [kurulum komutlarını](#try-the-simulator) çalıştırın. **AUTO** ışığı takip eder. **LOCAL** karttaki joystick’i, **REMOTE** arayüzdeki açı kontrollerini kullanır. **STOP** mevcut hedefleri sabitler.

Gerçek kart için [KiCad şemasını](hardware/stm32_solar_tracker.kicad_sch) inceleyin. STM32CubeIDE içinde firmware klasörünü mevcut proje olarak içe aktarın. Programlanmış kartı bağladıktan sonra desktop klasöründe sanal ortamı etkinleştirip `python solar_tracker_gui.py` komutunu çalıştırın. USB CDC portunu seçip PING ile bağlantıyı kontrol edin. Sanal kart testleri fiziksel mekanizmayı doğrulamaz.

## Licensing

See [STM32CubeF4 package terms](firmware/Package_license.md) and the license files in Drivers and Middlewares. Third-party components retain their respective notices. No additional license is granted for original project files.
