#!/usr/bin/env python3
"""STM32F411 Çift Eksenli Güneş Takip Sistemi — Master GUI v5.0 Giriş Noktası."""

import sys

from solar_tracker_app.main import main

if __name__ == "__main__":
    if "--automated" in sys.argv or "--demo" in sys.argv:
        from mock_stm32_live_test import run_automated, run_interactive

        sys.exit(run_automated() if "--automated" in sys.argv else run_interactive())
    sys.exit(main())
