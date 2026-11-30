"""Reproduce design estimates; assumed efficiencies are not measured results."""

import json
import math
from pathlib import Path

from reference import MAX_CONTENT, fragment, encode_message


def hata_urban_loss_db(f_mhz: float, base_m: float, mobile_m: float, km: float) -> float:
    """Okumura-Hata, small or medium city; indicative outside its 30-200 m base height range."""
    mobile = (1.1 * math.log10(f_mhz) - 0.7) * mobile_m - (1.56 * math.log10(f_mhz) - 0.8)
    return (69.55 + 26.16 * math.log10(f_mhz) - 13.82 * math.log10(base_m) - mobile
            + (44.9 - 6.55 * math.log10(base_m)) * math.log10(km))


def p1_tx_seconds(datagram_bytes: int, bit_rate: float = 4800, ramp_ms: float = 0.0) -> float:
    """P1 airtime of one datagram burst plus ramp/turnaround per fragment; excludes CCA and retries."""
    fragments = math.ceil(datagram_bytes / 86)
    return 8 * (datagram_bytes + 29 * fragments) / bit_rate + fragments * ramp_ms / 1000


# LoRa pilot profile (concept 04, D10): SX1262 catalogue values, 125 kHz, CR 4/5, explicit header, CRC on.
# Reticulum over an RNode-compatible interface: one header byte per LoRa frame, packets above 254 B in two frames.
# Preamble as in the RNode firmware (56775c51, Config.h:84-87, Utilities.h:1245-1259): max(18, ceil(24 ms / symbol)).
LORA = {"bw_hz": 125_000, "coding_rate_denominator_minus_4": 1, "preamble_symbols_min": 18, "preamble_target_ms": 24,
        "frame_header_bytes": 1, "single_frame_payload_max": 254, "chip_sensitivity_dbm": {7: -124.0, 8: -126.0},
        "rx_ma": 4.6}


def lora_preamble_symbols(sf: int) -> int:
    """RNode preamble rule: at least 18 symbols and at least 24 ms (SF7/125 kHz: 24 symbols, SF8: 18)."""
    return max(LORA["preamble_symbols_min"], math.ceil(LORA["preamble_target_ms"] * LORA["bw_hz"] / (1000 * 2 ** sf)))


def lora_frame_seconds(payload_bytes: int, sf: int, preamble_symbols: int | None = None) -> float:
    """Semtech time on air of one explicit-header LoRa frame with CRC (SX1261/2 data sheet, 6.1.4)."""
    preamble = lora_preamble_symbols(sf) if preamble_symbols is None else preamble_symbols
    symbol_s = 2 ** sf / LORA["bw_hz"]
    low_rate = 1 if symbol_s > 0.016 else 0
    cr = LORA["coding_rate_denominator_minus_4"]
    payload_symbols = 8 + max(math.ceil((8 * payload_bytes - 4 * sf + 28 + 16) / (4 * (sf - 2 * low_rate))) * (cr + 4), 0)
    return (preamble + 4.25 + payload_symbols) * symbol_s


def lora_tx_seconds(datagram_bytes: int, sf: int) -> float:
    """Airtime of one datagram (Reticulum packet plus IFAC) on the LoRa interface: one frame, or two frames
    above 254 B; excludes CCA. Two frames carry at most 508 B, so the packet before IFAC is at most 492 B."""
    if datagram_bytes > 2 * LORA["single_frame_payload_max"]:
        raise ValueError(f"{datagram_bytes} B does not fit in two LoRa frames")
    first = min(datagram_bytes, LORA["single_frame_payload_max"])
    frames = [first] + ([datagram_bytes - first] if datagram_bytes > first else [])
    return sum(lora_frame_seconds(b + LORA["frame_header_bytes"], sf) for b in frames)


def lxmf_packet_bytes(content_bytes: int) -> int:
    """Reticulum packet on the last hop for an opportunistic LXMF message (reference versions)."""
    plaintext = 80 + 19 + content_bytes
    return 19 + 32 + 16 + 16 * math.ceil((plaintext + 1) / 16) + 32


# WICI-Link v3 frames as in firmware/src: wici_link.h (header, network MAC, 255 B frame), wici_hop_auth.h
# (pairwise hop tag on unicast DATA and HACK; a HACK repeats 2 B of the DATA MAC), wici_beacon.h (BEACON content and sender signature, broadcast
# without hop tag) and envelope.h (envelope header and AEAD tag).
WICI = {"max_frame_bytes": 255, "link_header_bytes": 11, "link_mac_bytes": 8, "hop_tag_bytes": 8, "hack_echo_bytes": 2,
        "envelope_overhead_bytes": 25, "beacon_content_bytes": 73,
        "beacon_signature_bytes": 64, "ramp_ms": 3, "debt_multiplier": 13, "hop_attempts": 3,
        "contended_k2_cap_s": 0.25 * 3600}
# Framing of a unicast radio frame (header, network MAC, hop tag) around its payload.
WICI_UNICAST = WICI["link_header_bytes"] + WICI["link_mac_bytes"] + WICI["hop_tag_bytes"]
WICI_HACK = WICI_UNICAST + WICI["hack_echo_bytes"]
WICI_BEACON = (WICI["link_header_bytes"] + WICI["beacon_content_bytes"] + WICI["beacon_signature_bytes"]
               + WICI["link_mac_bytes"])
# Origin-signature bytes on a single frame, on part 1 and on part 2 of a two-part SA1 message. The first entry is
# the implemented v3 protocol (D21 option D, 2026-11-02); the second is v2 with a 64 B Ed25519 origin signature on
# every DATA frame, kept for the record of that decision.
WICI_SIGNATURE_VARIANTS = {"hop_tag_only": [0, 0, 0], "signature_every_frame": [64, 64, 64]}


def wici_tx_s(frame_bytes: int) -> float:
    """Silence-debt charge of one SF7 frame as lora::frameAirMs: airtime rounded up to 1 ms plus the ramp."""
    air_us = round(lora_frame_seconds(frame_bytes, 7) * 1e6)
    return (-(-air_us // 1000) + WICI["ramp_ms"]) / 1000


def wici_frames(content: int, signature: list[int]) -> list[int]:
    """Unicast DATA frame sizes of one SA1 message: one envelope, or two parts split in half as envelope::seal
    does (part 1 shortened when its signature overhead requires it)."""
    base = WICI_UNICAST + WICI["envelope_overhead_bytes"]
    single, first_sig, second_sig = signature
    if base + single + content <= WICI["max_frame_bytes"]:
        return [base + single + content]
    first = min((content + 1) // 2, WICI["max_frame_bytes"] - base - first_sig)
    frames = [base + first_sig + first, base + second_sig + content - first]
    if max(frames) > WICI["max_frame_bytes"]:
        raise ValueError(f"{content} B SA1 does not fit in two WICI-Link frames")
    return frames


def wici_attempts(hop_success: float) -> float:
    """Expected transmissions per hop with at most hop_attempts tries (each lost try is sent again)."""
    return sum((1 - hop_success) ** k for k in range(WICI["hop_attempts"]))


def wici_relay_s(uplink: list[int], downlink: list[int]) -> float:
    """Channel time of the relay before the OSP: it forwards every DATA frame and sends a HACK for each one it
    receives; each transmission adds 12 times its duration as silence debt."""
    frames = uplink + downlink
    return WICI["debt_multiplier"] * (sum(map(wici_tx_s, frames)) + len(frames) * wici_tx_s(WICI_HACK))


def wici_link_model(sizes: dict[str, int]) -> dict:
    """W10, the mixed trial, cold start and the hostile-node run through one relay for WICI-Link v3 and the v2
    origin signature it replaced. Best case without collisions or CCA deferrals; a design estimate, not a radio result."""
    hop_success, w10_limit_min, hostile_requests, hostile_limit_min = 0.95, 15, 20, 30
    retry = wici_attempts(hop_success)
    variants = {}
    for name, signature in WICI_SIGNATURE_VARIANTS.items():
        requests = ("button_request", "typical_request", "max_fields_request", "worst_button_request")
        frames = {k: wici_frames(sizes[k], signature) for k in requests + ("received", "max_status", "test")}
        cases = {}
        for request in requests:
            relay = wici_relay_s(frames[request], frames["received"])
            with_status = wici_relay_s(frames[request], frames["received"] + 2 * frames["max_status"])
            cases[request] = {"relay_s": relay, "fifty_requests_min": 50 * relay / 60,
                              "fifty_requests_min_hop_success": 50 * relay * retry / 60,
                              "margin_min_hop_success": w10_limit_min - 50 * relay * retry / 60,
                              "relay_s_with_read_and_decision": with_status,
                              "fifty_requests_with_read_and_decision_min": 50 * with_status / 60,
                              "mixed_trial_55_revisions_min": 55 * with_status / 60}
        variants[name] = {"max_payload_bytes": WICI["max_frame_bytes"] - WICI_UNICAST - signature[0],
                          "frames_bytes": frames, "cases": cases}
    implemented = variants["hop_tag_only"]
    largest = implemented["cases"]["max_fields_request"]
    # Hostile node in range of the relay with a valid key: K1 goes first, but before each relayed K1 DATA frame a
    # contended K2 frame of 255 B may already be on air (cap: 25 % of the channel hour, wici_airtime.h).
    k1_frames = hostile_requests * len(implemented["frames_bytes"]["max_fields_request"]
                                       + implemented["frames_bytes"]["received"])
    k2_s = min(k1_frames * WICI["debt_multiplier"] * wici_tx_s(WICI["max_frame_bytes"]), WICI["contended_k2_cap_s"])
    hostile = {"requests": hostile_requests, "limit_min": hostile_limit_min,
               "k1_relay_s": hostile_requests * largest["relay_s"], "k2_interleave_s": k2_s,
               "minutes_by_hop_success": {f"{p:g}": (hostile_requests * largest["relay_s"] + k2_s) * wici_attempts(p) / 60
                                          for p in (1.0, hop_success, 0.5)}}
    # Cold start of N stations: three BEACONs per station in the first 5 min and one start TEST with RECEIVED
    # through the relay before the OSP inside the TEST window (50 s x N). Single collision domain, no losses.
    test, received = implemented["frames_bytes"]["test"], implemented["frames_bytes"]["received"]
    # A -> relay -> OSP and back: every DATA frame goes twice on air and gets a HACK each time.
    exchange_s = 2 * sum(map(wici_tx_s, test + received)) + 2 * len(test + received) * wici_tx_s(WICI_HACK)
    relay_test_s = wici_relay_s(test, received)
    cold = {"beacon_frame_bytes": WICI_BEACON, "beacon_tx_s": wici_tx_s(WICI_BEACON), "test_frames_bytes": test,
            "test_exchange_tx_s": exchange_s, "relay_s_per_test": relay_test_s,
            "relay_share_of_test_window": relay_test_s / 50}
    for n in (10, 30, 50):
        airtime_s = n * (3 * wici_tx_s(WICI_BEACON) + exchange_s)
        cold[f"{n}_stations"] = {"beacon_airtime_first_5_min_s": 3 * n * wici_tx_s(WICI_BEACON),
                                 "total_airtime_min": airtime_s / 60, "share_of_test_window": airtime_s / (50 * n)}
    return {"assumptions": {**WICI, "hack_frame_bytes": WICI_HACK, "beacon_frame_bytes": WICI_BEACON,
                            "signature_variants_single_first_second_bytes": WICI_SIGNATURE_VARIANTS,
                            "hop_success": hop_success, "w10_limit_min": w10_limit_min, "sf": 7,
                            "preamble_symbols": lora_preamble_symbols(7)},
            "hack_tx_s": wici_tx_s(WICI_HACK), "attempts_at_hop_success": retry,
            "variants": variants, "hostile_node": hostile, "cold_start": cold}


# Reticulum interface access code on every P1 packet (radio.md, "Interfejs P1 w stosie Reticulum").
IFAC_BYTES = 16
PROOF_BYTES = 83  # implicit packet proof, Reticulum packet without IFAC


def p1_datagram(packet_bytes: int) -> int:
    """P1 datagram handed to the radio: Reticulum packet plus the IFAC inserted by the interface."""
    return packet_bytes + IFAC_BYTES


STATION = {"rail_v": 3.3, "rx_ma": 22.0, "tcxo_ma": 2.0, "tx_ma_13dbm": 45.0,
           "tx_fraction": 1 / 13, "lcd_5v_rail_ma": 0.5, "fram_buttons_supervisor_ma": 0.5,
           "front_light_ma": 15.0, "front_light_duty": 0.5 / 24,
           "alarm_led_ma": 5.0, "alarm_led_duty": 0.01, "buzzer_ma": 20.0, "buzzer_duty": 0.0025,
           "aa_vsys_v": 6.0, "aa_diode_v": 0.35, "aa_rail_efficiency": 0.85,
           "battery_vsys_v": 12.8, "battery_rail_efficiency": 0.80}
# Input-side quiescent currents per source; the converter Iq is inside its efficiency and is not added again.
# The cell path is a Schottky diode (no controller Iq); its drop scales the power drawn from the cells.
INPUT_SIDE_MA = {"aa": {"tps3710": 0.006, "ltc2955": 0.0012, "dividers": 0.01},
                 "12v": {"lm74800": 0.4, "uv_latch": 0.02, "tps3710": 0.006, "ltc2955": 0.0012, "dividers": 0.01}}
SOURCES = {"aa": ("aa_vsys_v", "aa_rail_efficiency"), "12v": ("battery_vsys_v", "battery_rail_efficiency")}


# Board v2 (hardware/plytka-v2/tools/design.py): pull-downs on lines the MCU keeps high all the time, also in light
# sleep: R12 1 kOhm on RF_RESET (3.3 mA), R64 10 kOhm on RXEN (0.33 mA, low only while transmitting) and R19 10 kOhm
# on the LCD DISP line (0.33 mA); firmware/src/cells.h, PULLDOWN_UA (PR 247). Not part of the archived P1 design.
V2_PULLDOWN_MA = 3.3 / 1.0 + 3.3 / 10.0 + 3.3 / 10.0


def station_rail_ma(mcu_ma: float, rx_ma: float | None = None, pulldown_ma: float = 0.0) -> float:
    """Average 3V3 rail current: always-on RX with TCXO, TX at the 1/13 debt limit, LCD, FRAM, light, alarm LED, buzzer,
    pull-downs of the board."""
    c = STATION
    return (mcu_ma + pulldown_ma + (c["rx_ma"] if rx_ma is None else rx_ma) + c["tcxo_ma"] + c["tx_fraction"] * c["tx_ma_13dbm"] + c["lcd_5v_rail_ma"]
            + c["fram_buttons_supervisor_ma"] + c["front_light_ma"] * c["front_light_duty"]
            + c["alarm_led_ma"] * c["alarm_led_duty"] + c["buzzer_ma"] * c["buzzer_duty"])


def station_power_w(mcu_ma: float, source: str = "aa", rx_ma: float | None = None, pulldown_ma: float = 0.0) -> float:
    """Station input power from one source: 3V3 rail through the converter plus that source's input-side currents."""
    c = STATION
    vsys_key, efficiency_key = SOURCES[source]
    diode = c["aa_vsys_v"] / (c["aa_vsys_v"] - c["aa_diode_v"]) if source == "aa" else 1.0
    return (c["rail_v"] * station_rail_ma(mcu_ma, rx_ma, pulldown_ma) / 1000 / c[efficiency_key] * diode
            + c[vsys_key] * sum(INPUT_SIDE_MA[source].values()) / 1000)


def calculate() -> dict:
    """Calculate prototype margins with explicit inputs from the design."""
    ac_w, efficiency, idle_w, diode_w = 35.0, 0.85, 8.0, 1.7
    station_wh = 24 * (ac_w / efficiency + idle_w + diode_w)
    phones_wh = 50 * 5 / 0.80
    usable_battery_wh = 12 * 60 * 0.50
    frames = fragment(b"x" * 600, b"12345678")
    tx_s = sum(len(f) * 8 / 4800 for f in frames)
    primary_r, secondary_r, turns_ratio = 0.012, 25.0, 42
    high_i = 150 / 230
    low_i = high_i * turns_ratio
    mosfet_hot_r = 0.00305 * 1.7
    required_low_v = 230 / turns_ratio + low_i * primary_r + high_i * secondary_r / turns_ratio + low_i * 2 * mosfet_hot_r
    bus_v, modulation_max = 10.6, 0.9
    available_low_v = bus_v * modulation_max / math.sqrt(2)
    c_bus, delta_v, loop_r = 0.0176, 5.5, 0.04
    request = [1, 0, "0" * 32, 65535, 4, 65535, "x" * 64, "x" * 96, 2]
    f_mhz, tx_dbm, antenna_dbi, cable_db, sensitivity_dbm = 869.525, 13.0, 2.15, 1.0, -110.0
    fixed_cable_db = 2.5  # fixed installation: outdoor cable, GDT, gland, adapters and indoor cable (e.g. 6 m LMR-240)
    frontend_loss_db, ramp_ms_assumed = 3.0, 2.0
    link_gain_db = tx_dbm + 2 * antenna_dbi - 2 * cable_db
    urban = {f"base_{b:g}m_mobile_{m:g}m": hata_urban_loss_db(f_mhz, b, m, 1.0) for b, m in ((30, 1.5), (10, 1.5), (10, 3))}
    smallest_cycle_s = 13 * len(fragment(b"x", b"12345678")[0]) * 8 / 4800
    eeprom_pages, eeprom_endurance = 8192 // 32, 1_000_000
    reserve, aa_set_wh, battery_wh = 1.2, 4 * 4.5 * 0.8, usable_battery_wh
    # Hold-up after the VSYS comparator (3.4 V) until the converter stops (2.7 V): C >= 2 P t / (V1^2 - V2^2).
    # Load: TX 13 dBm, active MCU (worst variant), TCXO, LCD and FRAM; light, LED and buzzer are switched off first.
    holdup_v1, holdup_v2, holdup_t_s, holdup_selected_uf = 3.4, 2.7, 0.002, 680.0
    holdup_rail_ma = STATION["tx_ma_13dbm"] + 60.0 + STATION["tcxo_ma"] + STATION["lcd_5v_rail_ma"] + STATION["fram_buttons_supervisor_ma"]
    holdup_w = STATION["rail_v"] * holdup_rail_ma / 1000 / STATION["aa_rail_efficiency"]
    holdup_c_uf = 2 * holdup_w * holdup_t_s / (holdup_v1**2 - holdup_v2**2) * 1e6
    # TCXO budget until the next yearly check (ppm), linear sum against the P1 limit of 2.5 ppm.
    tcxo_ppm = {"temperature": 0.5, "calibration": 0.3, "supply_and_load": 0.2, "ageing_to_next_check": 1.0}
    host = {}
    for host_ac_w in (15.0, 35.0, 60.0):
        input_w = host_ac_w / efficiency + idle_w + diode_w
        host[f"{host_ac_w:g}w_ac"] = {"input_w": input_w, "wh_24h_with_reserve": 24 * input_w * reserve,
                                      "battery_equivalents": math.ceil(24 * input_w * reserve / battery_wh)}
    holdup = {"comparator_v": holdup_v1, "converter_stop_v": holdup_v2, "hold_s": holdup_t_s,
              "load_rail_ma": holdup_rail_ma, "load_w": holdup_w,
              "required_uf": holdup_c_uf, "selected_uf": holdup_selected_uf,
              "selected_to_required_ratio": holdup_selected_uf / holdup_c_uf}

    def level1_for(rx_ma: float, pulldown_ma: float = 0.0) -> dict:
        """Station level 1 energy for one radio receiver current: variants, W23 limit, buffer battery, laptop relay."""
        variants = {}
        # Standby relay (concept 06): ESP32-S3 in light sleep between packets, woken by DIO1 of the always-on radio.
        # 3 mA = 0.38 mA chip with 8 MB octal PSRAM (data sheet, table 5-10), 1-2 mA DevKitC fed at 3V3 (power LED,
        # RGB LED, CP2102N, back-fed LDO) and wake-ups for packets, timers and EXTCOMIN; to be measured.
        for name, mcu_ma in (("nrf52840", 3.0), ("esp32_s3_czuwanie", 3.0), ("esp32_s3_30ma", 30.0),
                             ("esp32_s3_45ma", 45.0), ("esp32_s3_60ma", 60.0)):
            power_w = station_power_w(mcu_ma, rx_ma=rx_ma, pulldown_ma=pulldown_ma)
            day_wh = 24 * power_w * reserve
            power_12v_w = station_power_w(mcu_ma, "12v", rx_ma=rx_ma, pulldown_ma=pulldown_ma)
            day_12v_wh = 24 * power_12v_w * reserve
            variants[name] = {"mcu_ma_assumed": mcu_ma, "rail_ma": station_rail_ma(mcu_ma, rx_ma, pulldown_ma), "input_w": power_w,
                              "wh_24h_with_reserve": day_wh, "aa_set_hours": aa_set_wh / day_wh * 24,
                              "input_w_12v": power_12v_w, "wh_24h_with_reserve_12v": day_12v_wh,
                              "battery_12v_days": battery_wh / day_12v_wh,
                              "battery_12v_hours": battery_wh / day_12v_wh * 24}
        # Highest average 3V3 current that still meets W23 (48 h on the AA set, with reserve); independent of the radio.
        w23_input_w = aa_set_wh / 48 / reserve
        w23_rail_ma = ((w23_input_w - STATION["aa_vsys_v"] * sum(INPUT_SIDE_MA["aa"].values()) / 1000)
                       * STATION["aa_rail_efficiency"] * (1 - STATION["aa_diode_v"] / STATION["aa_vsys_v"])
                       / STATION["rail_v"] * 1000)
        laptop_wh = (host["15w_ac"]["wh_24h_with_reserve"], host["60w_ac"]["wh_24h_with_reserve"])
        return {"assumptions": {**STATION, "rx_ma": rx_ma, "pulldown_ma": pulldown_ma, "input_side_ma": INPUT_SIDE_MA,
                                "input_side_ma_total": {k: sum(v.values()) for k, v in INPUT_SIDE_MA.items()},
                                "reserve_fraction": 0.20,
                                "aa_set_usable_wh": aa_set_wh, "aa_cell_wh": 4.5, "aa_usable_fraction": 0.8},
                "wh_24h_with_reserve_range": [min(min(v["wh_24h_with_reserve"], v["wh_24h_with_reserve_12v"])
                                                  for v in variants.values()),
                                              max(max(v["wh_24h_with_reserve"], v["wh_24h_with_reserve_12v"])
                                                  for v in variants.values())],
                "holdup": holdup, "variants": variants,
                "fixed_relay_buffer_psu_13_8v": {
                    "note": "Mains failure: station runs from the buffer battery through the 12 V input",
                    "battery_v": 12, "usable_fraction_assumed": 0.5,
                    "hours": {f"{ah}ah": {name: ah * 12 * 0.5 / variants[name]["wh_24h_with_reserve_12v"] * 24
                                          for name in ("nrf52840", "esp32_s3_czuwanie", "esp32_s3_60ma")} for ah in (7, 17)}},
                "w23_max_rail_ma_on_aa": w23_rail_ma,
                "w23_max_mcu_ma_on_aa": w23_rail_ma - station_rail_ma(0.0, rx_ma, pulldown_ma),
                "laptop_relay_wh_24h_with_reserve": list(laptop_wh),
                "laptop_relay_to_station_ratio": [laptop_wh[0] / variants["esp32_s3_60ma"]["wh_24h_with_reserve"],
                                                  laptop_wh[1] / variants["nrf52840"]["wh_24h_with_reserve"]]}
    mid = "0" * 32
    location = "ul. Kasztanowa 17A, wejście od podwórza, piwnica"
    sa1 = {
        "typical_request": [1, 0, mid, 0, 2, 8, location, "Brak wody pitnej i leków na nadciśnienie, dwie osoby starsze, dzieci", 1],
        "max_fields_request": [1, 0, mid, 65535, 4, 65535, "x" * 64, "x" * 96, 2],
        "button_request": [1, 0, mid, 0, 2, 999, location, "", 2],
        "worst_button_request": [1, 0, mid, 65535, 4, 999, "x" * 64, "x" * 96, 2],  # preset phrase <= 96 B
        "received": [1, 1, mid, 65535, 1, 1],
        "max_status": [1, 2, mid, 65535, 2147483647, 6],
        "max_bulletin": [1, 4, mid, 2147483647, "x" * 192],
        "worst_reply": [1, 3, mid, 65535, 2147483647, "x" * 96],
        "test": [1, 5, mid, 0, 9, 1, "x" * 64, "test", 0],
    }
    opportunistic_content_estimate, link_content_estimate = 284, 316
    sizes = {k: len(encode_message(v)) for k, v in sa1.items()}
    proof = p1_datagram(PROOF_BYTES)
    relay_packets = {"typical_request": p1_datagram(lxmf_packet_bytes(sizes["typical_request"])),
                     "max_fields_request": p1_datagram(lxmf_packet_bytes(sizes["max_fields_request"])),
                     "received": p1_datagram(lxmf_packet_bytes(sizes["received"])), "packet_proof": proof}
    transport_id = 16
    status_packet = p1_datagram(lxmf_packet_bytes(sizes["max_status"]))
    bulletin_packet = p1_datagram(lxmf_packet_bytes(sizes["max_bulletin"]) + transport_id)
    slow_per_request = [13 * (p1_tx_seconds(relay_packets[r], 1200) + p1_tx_seconds(relay_packets["received"], 1200)
                              + 2 * p1_tx_seconds(proof, 1200)) for r in ("typical_request", "max_fields_request")]
    collinear_dbi = 5.5

    def network_for(tx_seconds, max_datagram: int) -> dict:
        """W10 relay budget, network capacity and LXMF retry spacing for one radio profile (airtime function, largest
        datagram the interface accepts). Cycle 13t per datagram and node at the silence debt limit."""
        relay_cycle = {k: 13 * tx_seconds(v) for k, v in relay_packets.items()}
        per_request = [relay_cycle[r] + relay_cycle["received"] + 2 * relay_cycle["packet_proof"]
                       for r in ("typical_request", "max_fields_request")]
        # Network capacity without losses. A station reaches the OSP through the relay next to it; packets sent by
        # the OSP towards the relay carry a 16 B transport id.
        capacity = {}
        for r in ("max_fields_request", "typical_request"):
            osp_tx = [proof, relay_packets["received"] + transport_id] + 2 * [status_packet + transport_id]
            relay_tx = [relay_packets[r], proof, relay_packets["received"]] + 2 * [status_packet] + 3 * [proof]
            osp_s = sum(13 * tx_seconds(b) for b in osp_tx)
            relay_s = sum(13 * tx_seconds(b) for b in relay_tx)
            capacity[r] = {"osp_tx_packets_bytes": osp_tx, "osp_s_per_request": osp_s, "osp_requests_per_h": 3600 / osp_s,
                           "relay_tx_packets_bytes": relay_tx, "relay_s_per_request": relay_s,
                           "relay_requests_per_h": 3600 / relay_s}
        bulletin_s = 13 * tx_seconds(bulletin_packet)
        # LXMF retry spacing for opportunistic messages (A2): max(60 s, 2 x hops x 13 x TX of the largest datagram
        # + current silence debt + radio queue drain). Largest own datagram: SA1 limit 256 B on the first hop.
        largest_own_datagram = p1_datagram(lxmf_packet_bytes(MAX_CONTENT) + transport_id)
        largest_cycle_s = 13 * tx_seconds(largest_own_datagram)
        worst_debt_s = 12 * tx_seconds(max_datagram)
        full_queue_s = 4 * 13 * tx_seconds(max_datagram)
        retry = {"largest_own_datagram_bytes": largest_own_datagram, "largest_datagram_cycle_s": largest_cycle_s,
                 "floor_s": 60.0, "max_datagram_bytes": max_datagram, "worst_debt_s": worst_debt_s,
                 "full_queue_4x_max_datagram_s": full_queue_s}
        for hops in (1, 2):
            retry[f"{hops}_hop_round_trip_s"] = 2 * hops * largest_cycle_s
            retry[f"{hops}_hop_min_interval_empty_network_s"] = max(60.0, 2 * hops * largest_cycle_s)
            retry[f"{hops}_hop_min_interval_worst_debt_full_queue_s"] = max(60.0, 2 * hops * largest_cycle_s
                                                                            + worst_debt_s + full_queue_s)
        return {
            "relay_w10": {"packets_bytes": relay_packets, "tx_plus_quiet_s": relay_cycle,
                          "per_request_s": per_request, "fifty_requests_min": [50 * t / 60 for t in per_request],
                          "per_retry_s": [relay_cycle["typical_request"], relay_cycle["max_fields_request"]],
                          "status_packet_bytes": status_packet,
                          "fifty_requests_with_two_status_min": 50 * capacity["max_fields_request"]["relay_s_per_request"] / 60,
                          "quiet_10t_throughput_gain": 13 / 11 - 1,
                          "tx_plus_quiet_s_by_datagram": {f"{b}b": 13 * tx_seconds(b) for b in (100, 250, 500, max_datagram)}},
            "network_capacity": {"note": "No losses, collisions, CCA, cold routes or retries; per node at the debt limit",
                                 "per_request": capacity,
                                 "osp_requests_per_h": capacity["max_fields_request"]["osp_requests_per_h"],
                                 "relay_before_osp_requests_per_h": capacity["max_fields_request"]["relay_requests_per_h"],
                                 "bulletin_packet_bytes": bulletin_packet, "bulletin_s_per_station": bulletin_s,
                                 "bulletin_osp_tx_min": {f"{n}_stations": n * bulletin_s / 60 for n in (10, 30, 50)},
                                 "test_window_s_per_station": 50,
                                 "test_window_min": {f"{n}_stations": 50 * n / 60 for n in (10, 30, 50)}},
            "lxmf_retry": retry}

    p1_network = network_for(p1_tx_seconds, 600)
    p1_per_request = p1_network["relay_w10"]["per_request_s"]
    fixed_gain_db = tx_dbm + 2 * antenna_dbi - 2 * fixed_cable_db
    # LoRa pilot profile on the same packets, the same silence debt (cycle 13t) and the same link budget as P1.
    lora = {"assumptions": {**LORA, "chip_sensitivity_dbm": {f"sf{k}": v for k, v in LORA["chip_sensitivity_dbm"].items()},
                            "frontend_loss_db": frontend_loss_db, "tx_dbm": tx_dbm,
                            "quiet_after_tx": "12t, as P1 (band limit 10%)"}}
    for sf in (7, 8):
        tx = {k: lora_tx_seconds(v, sf) for k, v in relay_packets.items()}
        per_req = [13 * (tx[r] + tx["received"] + 2 * tx["packet_proof"]) for r in ("typical_request", "max_fields_request")]
        relay_two_status = [relay_packets["max_fields_request"], proof, relay_packets["received"]] + 2 * [status_packet] + 3 * [proof]
        relay_two_status_s = sum(13 * lora_tx_seconds(b, sf) for b in relay_two_status)
        osp_two_status = [proof, relay_packets["received"] + transport_id] + 2 * [status_packet + transport_id]
        osp_two_status_s = sum(13 * lora_tx_seconds(b, sf) for b in osp_two_status)
        connector_dbm = LORA["chip_sensitivity_dbm"][sf] + frontend_loss_db
        lora[f"sf{sf}"] = {
            "tx_s": tx, "two_frame_datagram_max_bytes": 2 * LORA["single_frame_payload_max"],
            "two_frame_packet_max_before_ifac_bytes": 2 * LORA["single_frame_payload_max"] - IFAC_BYTES,
            "tx_s_two_frame_max": lora_tx_seconds(2 * LORA["single_frame_payload_max"], sf), "relay_per_request_s": per_req,
            "fifty_requests_min": [50 * t / 60 for t in per_req],
            "relay_s_per_request_two_status": relay_two_status_s,
            "fifty_requests_with_two_status_min": 50 * relay_two_status_s / 60,
            "mixed_trial_55_revisions_min": 55 * relay_two_status_s / 60,
            "relay_before_osp_requests_per_h": 3600 / relay_two_status_s,
            "osp_requests_per_h": 3600 / osp_two_status_s,
            "ratio_to_p1_fifty_requests": per_req[1] / p1_per_request[1],
            "bulletin_s_per_station": 13 * lora_tx_seconds(bulletin_packet, sf),
            "bulletin_osp_tx_min_50_stations": 50 * 13 * lora_tx_seconds(bulletin_packet, sf) / 60,
            "preamble_symbols": lora_preamble_symbols(sf),
            "announce_tx_s": lora_tx_seconds(p1_datagram(19 + 170 + transport_id), sf),
            # Working bitrate declared to the stack until T3 (oprogramowanie.md, "Ogłoszenia adresu"): the station
            # announce with IFAC over its own airtime, 8 x L / airtime(L); no silence debt (the queue counts it).
            "declared_bitrate_b_s": 8 * p1_datagram(19 + 170 + transport_id)
                                    / lora_tx_seconds(p1_datagram(19 + 170 + transport_id), sf),
            "announce_tx_ratio_to_p1": lora_tx_seconds(p1_datagram(19 + 170 + transport_id), sf)
                                       / p1_tx_seconds(p1_datagram(19 + 170 + transport_id)),
            "connector_sensitivity_dbm": connector_dbm,
            "gain_over_p1_target_db": sensitivity_dbm - connector_dbm,
            "hata_urban_margin_1km_db": {k: link_gain_db - v - connector_dbm for k, v in urban.items()},
            "hata_urban_margin_1km_fixed_installation_db": {k: fixed_gain_db - v - connector_dbm for k, v in urban.items()}}
    # FRAM occupancy by role (oprogramowanie.md, "Pamięć FRAM według roli"); conservative fixed-size slots.
    # Every record: header 16 B (number, type, length, version) + AEAD tag 16 B. Sizes are assumptions, not a layout.
    fram_record_overhead = 16 + 16
    fram_b = {"intent_slot": MAX_CONTENT + 40 + fram_record_overhead,  # + destination, id/revision/event, state, timers
              "mailbox_slot": MAX_CONTENT + 32 + fram_record_overhead,  # + sender, receive time, state
              "route_identity_entry": 64 + 16 + 32 + 170 + fram_record_overhead,  # key, hash, path, cached announce
              "receipt_key_entry": 48, "event_log": 32 * 1024, "uptime_and_silence_debt": 1024,
              "station_card_entry": 64 + 16 + 16 + 24 + fram_record_overhead}  # key, address hash, name, state/time
    fram_counts = {"station": {"intents": 128, "mailbox": 128, "incoming": 0, "routes": 256, "receipt_keys": 256,
                               "station_cards": 0},
                   "osp": {"intents": 512, "mailbox": 0, "incoming": 128, "routes": 256, "receipt_keys": 1024,
                           "station_cards": 256}}
    fram_size_kib = 512  # 4 Mbit in every station (oprogramowanie.md)
    fram_kib = {}
    for role, n in fram_counts.items():
        parts = {"outgoing_queue": n["intents"] * fram_b["intent_slot"],
                 "mailbox": n["mailbox"] * fram_b["mailbox_slot"],
                 "incoming": n["incoming"] * fram_b["intent_slot"],
                 "routes_identities_announces": n["routes"] * fram_b["route_identity_entry"],
                 "highest_event_and_receipt_keys": n["receipt_keys"] * fram_b["receipt_key_entry"],
                 "station_cards": n["station_cards"] * fram_b["station_card_entry"],
                 "event_log": fram_b["event_log"], "uptime_and_silence_debt": fram_b["uptime_and_silence_debt"]}
        total = sum(parts.values())
        fram_kib[role] = {"parts_kib": {k: v / 1024 for k, v in parts.items()}, "total_kib": total / 1024,
                          "fits_256_kib": total <= 256 * 1024, "fits_fram": total <= fram_size_kib * 1024,
                          "occupancy_of_fram": total / (fram_size_kib * 1024),
                          "occupancy_of_256_kib": total / (256 * 1024)}
    # Station RAM for the stack tables (oprogramowanie.md, "Pojemności stosu"): reference layout keeps full 32 B
    # packet hashes and whole route entries in RAM; the specified layout keeps 8 B hashes and a route index.
    ram_kib = {"nrf52840_total": 256,
               "hashlist_4096_full_32b": 4096 * 32 / 1024, "hashlist_4096_truncated_8b": 4096 * 8 / 1024,
               "routes_256_full_in_ram": 256 * fram_b["route_identity_entry"] / 1024,
               "route_index_256x16b": 256 * 16 / 1024}
    ram_kib["reference_layout_kib"] = ram_kib["hashlist_4096_full_32b"] + ram_kib["routes_256_full_in_ram"]
    ram_kib["specified_layout_kib"] = ram_kib["hashlist_4096_truncated_8b"] + ram_kib["route_index_256x16b"]
    ram_kib["reference_layout_share_of_nrf52840"] = ram_kib["reference_layout_kib"] / 256
    ram_kib["specified_layout_share_of_nrf52840"] = ram_kib["specified_layout_kib"] / 256
    # Cold network start of N stations inside the TEST start window (50 s x N): every transport station rebroadcasts
    # each announce once (no losses), Reticulum limits announces on an interface to a share of wall-clock time at the
    # declared interface bitrate, each station asks once for a path to the OSP and sends one start TEST through the
    # relay next to the OSP.
    # Announce = 19 B header + cached announce (170 B) + 16 B transport id; path request = 19 B header + target hash,
    # requesting transport id and tag (3 x 16 B); path response = announce replay. All datagrams carry the IFAC.
    announce_cap = 0.02
    announce_bytes = p1_datagram(19 + 170 + transport_id)
    path_request_bytes = p1_datagram(19 + 3 * 16)
    test_packet = p1_datagram(lxmf_packet_bytes(sizes["test"]))
    # TEST A -> B -> OSP: A sends TEST, B forwards it, OSP proves and sends RECEIVED, B forwards both, A proves.
    test_chain = [test_packet + transport_id, test_packet, proof, proof,
                  relay_packets["received"] + transport_id, relay_packets["received"], proof, proof]

    def cold_start_for(tx_seconds) -> dict:
        announce_tx_s = tx_seconds(announce_bytes)
        path_request_tx_s = tx_seconds(path_request_bytes)
        test_tx_s = sum(tx_seconds(b) for b in test_chain)
        out = {"announce_bytes": announce_bytes, "announce_tx_s": announce_tx_s,
               "announce_cap_share_of_wall_clock": announce_cap,
               "path_request_bytes": path_request_bytes, "path_request_tx_s": path_request_tx_s,
               "test_packet_bytes": test_packet, "test_exchange_tx_s": test_tx_s}
        for n in (10, 30, 50):
            window_s = 50 * n
            announce_air_s = n * n * announce_tx_s
            # Best case: the nearest neighbour answers from its path table (request + response once).
            # Worst case: nobody knows the OSP, the request floods all N stations and the response returns over 2 hops.
            path_best_s = n * (path_request_tx_s + announce_tx_s)
            path_worst_s = n * (n * path_request_tx_s + 2 * announce_tx_s)
            test_air_s = n * test_tx_s
            out[f"{n}_stations"] = {
                "network_announce_transmissions": n * n,
                "channel_airtime_min_single_collision_domain": announce_air_s / 60,
                "per_station_tx_plus_quiet_min": n * 13 * announce_tx_s / 60,
                "per_hop_drain_at_cap_min": n * announce_tx_s / announce_cap / 60,
                "test_window_min": window_s / 60,
                "path_request_airtime_min": [path_best_s / 60, path_worst_s / 60],
                "test_airtime_min": test_air_s / 60,
                "total_airtime_min": [(announce_air_s + path_best_s + test_air_s) / 60,
                                      (announce_air_s + path_worst_s + test_air_s) / 60],
                "share_of_test_window": [(announce_air_s + path_best_s + test_air_s) / window_s,
                                         (announce_air_s + path_worst_s + test_air_s) / window_s],
                "announce_drain_exceeds_window": n * announce_tx_s / announce_cap > window_s}
        return out

    # Main profile: LoRa SF7 on the SX1262 (D10). P1 (own FSK profile, CC1120) stays under "p1_archiwalny".
    main_sf = 7
    lora_tx7 = lambda b: lora_tx_seconds(b, main_sf)
    main_network = network_for(lora_tx7, 2 * LORA["single_frame_payload_max"])
    p1_archive = {
        "note": "Archived P1 profile (own FSK 4800 bit/s, CC1120 receiver 22 mA); superseded by LoRa SF7 (D10)",
        "station_level1": level1_for(STATION["rx_ma"]),
        **{k: v for k, v in p1_network.items() if k != "relay_w10"},
        "relay_w10": {
            **p1_network["relay_w10"],
            "fifty_requests_min_at_1200_bit_s": [50 * t / 60 for t in slow_per_request],
            "ramp_ms_per_fragment_assumed": ramp_ms_assumed,
            "p1_tx_plus_quiet_s_with_ramp": {f"{b}b": 13 * p1_tx_seconds(b, ramp_ms=ramp_ms_assumed)
                                             for b in (100, 250, 500, 600)}},
        "cold_start_announces": cold_start_for(p1_tx_seconds)}
    result = {
        "assumptions": {"station_ac_w": ac_w, "conversion_efficiency_excluding_idle": efficiency,
                        "inverter_idle_w": idle_w, "diode_loss_w": diode_w,
                        "phone_count": 50, "phone_energy_each_wh": 5,
                        "phone_path_efficiency": 0.80, "battery_v": 12,
                        "battery_ah": 60, "usable_fraction_assumed": 0.50,
                        "reserve_fraction": 0.20, "mosfet_hot_resistance_factor": 1.7,
                        "hotplug_loop_resistance_assumed_ohm": loop_r},
        "main_radio_profile": f"LoRa SF{main_sf}, 125 kHz, SX1262",
        "station_level1": level1_for(LORA["rx_ma"], V2_PULLDOWN_MA),
        "level3_pools": {"laptop_router_wh_with_reserve": station_wh * reserve,
                         "laptop_router_batteries": math.ceil(station_wh * reserve / battery_wh),
                         "phones_wh_with_reserve": phones_wh * reserve,
                         "phones_batteries": math.ceil(phones_wh * reserve / battery_wh),
                         "separate_pool_batteries": math.ceil(station_wh * reserve / battery_wh) + math.ceil(phones_wh * reserve / battery_wh),
                         "lead_acid_capacity_factor_0c_assumed": 0.8,
                         "batteries_at_0c_combined": math.ceil((station_wh + phones_wh) * reserve / (battery_wh * 0.8)),
                         "host_sweep": host},
        "sa1_sizes": {"content_bytes": sizes, "opportunistic_content_estimate": opportunistic_content_estimate,
                      "link_content_estimate": link_content_estimate,
                      "fits_one_opportunistic_packet": {k: v <= opportunistic_content_estimate for k, v in sizes.items()}},
        "wici_link": wici_link_model(sizes),
        **main_network,
        "lora_pilot": lora,
        "fram_by_role": {"record_bytes_assumed": fram_b, "counts": fram_counts, "roles": fram_kib,
                         "fram_stacja_kib": fram_kib["station"]["total_kib"], "fram_osp_kib": fram_kib["osp"]["total_kib"],
                         "fram_size_kib": fram_size_kib},
        "station_ram_kib": ram_kib,
        "cold_start_announces": cold_start_for(lora_tx7),
        "p1_archiwalny": p1_archive,
        "tcxo_budget_ppm": {**tcxo_ppm, "linear_sum": sum(tcxo_ppm.values()),
                            "root_sum_square": math.sqrt(sum(v**2 for v in tcxo_ppm.values())),
                            "p1_limit": 2.5, "linear_sum_hz_at_carrier": sum(tcxo_ppm.values()) * f_mhz,
                            "p1_limit_hz_at_carrier": 2.5 * f_mhz,
                            "mutual_offset_both_at_limit_hz": 2 * 2.5 * f_mhz},
        "energy": {"station_24h_wh": station_wh, "phones_wh": phones_wh,
                   "total_wh": station_wh + phones_wh,
                   "total_with_reserve_wh": (station_wh + phones_wh) * 1.2,
                   "usable_wh_per_assumed_battery": usable_battery_wh,
                   "battery_equivalents_rounded_up": math.ceil((station_wh + phones_wh) * 1.2 / usable_battery_wh)},
        "radio": {"max_fragments": len(frames), "max_datagram_air_bytes": sum(map(len, frames)),
                  "tx_seconds_excluding_ramp": tx_s, "quiet_seconds": 12 * tx_s,
                  "cycle_seconds": 13 * tx_s, "steady_tx_fraction": 1 / 13,
                  "ideal_payload_bytes_hour_for_600b_datagrams": 600 * 3600 / (13 * tx_s),
                  "free_space_loss_1km_db": 32.44 + 20 * math.log10(869.525),
                  "link_gain_excluding_path_db": link_gain_db,
                  "free_space_margin_1km_db": link_gain_db - (32.44 + 20 * math.log10(f_mhz)) - sensitivity_dbm,
                  "hata_urban_loss_1km_db": urban,
                  "hata_urban_margin_1km_db": {k: link_gain_db - v - sensitivity_dbm for k, v in urban.items()},
                  "sensitivity_target_at_connector_dbm": sensitivity_dbm,
                  "frontend_loss_assumed_db": frontend_loss_db,
                  "chip_sensitivity_needed_for_target_dbm": sensitivity_dbm - frontend_loss_db,
                  "hata_urban_margin_1km_if_chip_meets_target_only_db": {
                      k: link_gain_db - v - sensitivity_dbm - frontend_loss_db for k, v in urban.items()},
                  "fresnel_radius_midpoint_1km_m": 17.32 * math.sqrt(0.5 * 0.5 / (f_mhz / 1000)),
                  "eeprom_writes_per_day_worst": 86400 / smallest_cycle_s,
                  "eeprom_years_worst_1m_cycles_256_pages": eeprom_pages * eeprom_endurance / (86400 / smallest_cycle_s) / 365,
                  "worst_request_content_bytes": len(encode_message(request)),
                  "erp_dipole_dbm": tx_dbm - cable_db + antenna_dbi - 2.15,
                  "erp_collinear_dbm": tx_dbm - cable_db + collinear_dbi - 2.15,
                  "erp_limit_dbm": 27.0,
                  "collinear_gain_both_ends_db": 2 * (collinear_dbi - antenna_dbi),
                  "hata_urban_margin_1km_collinear_db": {k: link_gain_db + 2 * (collinear_dbi - antenna_dbi) - v - sensitivity_dbm
                                                         for k, v in urban.items()},
                  "fade_margin_for_99_of_100_assumed_db": 10.0,
                  "fram_years_worst_1e13_cycles": 1e13 / (86400 / smallest_cycle_s) / 365,
                  "fixed_installation": {
                      "cable_and_fittings_loss_each_end_db": fixed_cable_db,
                      "link_gain_excluding_path_db": fixed_gain_db,
                      "free_space_margin_1km_db": fixed_gain_db - (32.44 + 20 * math.log10(f_mhz)) - sensitivity_dbm,
                      "hata_urban_margin_1km_db": {k: fixed_gain_db - v - sensitivity_dbm for k, v in urban.items()},
                      "hata_urban_margin_1km_if_chip_meets_target_only_db": {
                          k: fixed_gain_db - v - sensitivity_dbm - frontend_loss_db for k, v in urban.items()},
                      "hata_urban_margin_1km_collinear_db": {
                          k: fixed_gain_db + 2 * (collinear_dbi - antenna_dbi) - v - sensitivity_dbm for k, v in urban.items()},
                      "erp_dipole_dbm": tx_dbm - fixed_cable_db + antenna_dbi - 2.15,
                      "erp_collinear_dbm": tx_dbm - fixed_cable_db + collinear_dbi - 2.15}},
        "charger": {"nominal_feedback_v": 1.23 * (1 + 3.16),
                    "nominal_crowbar_v": 2.495 * (1 + 9.31 / 8.20),
                    "untrimmed_max_output_v": 1.267 * (1 + 3.16),
                    "crowbar_min_minus_untrimmed_max_v": 5.30 - 1.267 * (1 + 3.16),
                    "input_current_at_60w_80percent_11_5v_a": 60 / 0.8 / 11.5,
                    "inductor_ripple_at_16v_min_frequency_a": (16 - 5.1168) * (5.1168 / 16) / (68e-6 * 127e3)},
        "inverter": {"secondary_current_150w_resistive_a": high_i,
                     "primary_current_ideal_a": low_i,
                     "required_primary_rms_v_resistive_estimate": required_low_v,
                     "available_primary_rms_v": available_low_v,
                     "rms_voltage_margin_v": available_low_v - required_low_v,
                     "transformer_copper_loss_w_estimate": low_i**2 * primary_r + high_i**2 * secondary_r,
                     "bridge_conduction_loss_w_estimate": low_i**2 * 2 * mosfet_hot_r,
                     "core_flux_at_230v_t": 230 / (4.44 * 50 * 840 * 0.0014),
                     "filter_undamped_resonance_hz": 1 / (2 * math.pi * math.sqrt(0.01 * 1e-6)),
                     "bleeder_325v_to_50v_seconds": 300e3 * 1.47e-6 * math.log(325 / 50)},
        "hotplug": {"initial_current_a_model": delta_v / loop_r,
                    "decay_time_constant_s": loop_r * c_bus,
                    "i_squared_t_a2s_model": (delta_v / loop_r)**2 * loop_r * c_bus / 2},
        "limits": ["No radio range measurement; Hata is used below its 30 m base height range",
                   "Station currents are catalogue assumptions, not measurements; AA capacity depends on load and temperature",
                   "AA hours assume Li-FeS2 cells; alkaline and NiMH lose much of their capacity at -10 to -20 C",
                   "Receiver front-end loss and per-fragment ramp time are assumptions until measured in T4",
                   "LXMF packet sizes follow the reference Reticulum e40191b and LXMF c3ff2d6 structure, not captured traffic",
                   "No transformer leakage or PSU inrush model",
                   "No switching, magnetic or reactive current losses in voltage margin",
                   "No battery capacity measurement",
                   "Network capacity is per node at the debt limit; shared channel, hidden nodes and retries reduce it",
            "Cold start: one rebroadcast per announce and station, one path request per station (best and worst case), single collision domain, no losses, retries or announce suppression",
                   "Fixed installation loss of 2.5 dB per end is an assumption until the installed cable is measured",
                   "LoRa: catalogue SX1262 sensitivity and RX current, RNode frame split and preamble rule are taken from the RNode firmware source, not measured; the pilot board power path is modelled with the R02 converter assumptions", "No thermal or electrical safety verification"],
    }
    if available_low_v <= required_low_v:
        raise ValueError("Insufficient estimated transformer headroom")
    if max(sizes.values()) > MAX_CONTENT:
        raise ValueError("Application content limit exceeded")
    return result


if __name__ == "__main__":
    result = calculate()
    Path(__file__).with_name("wyniki.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
