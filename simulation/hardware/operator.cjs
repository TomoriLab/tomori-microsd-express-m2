// A person acts on the visible SAFE light. Electrical checks are independent observers.
const fs = require("node:fs");
const path = require("node:path");
const { parseArgs } = require("node:util");

class CardOperator {
    constructor(config, io) {
        this.config = config;
        this.io = io;
        this.card = "original";
        this.events = [];
        this.lightEpoch = 0;
        this.lastPresence = undefined;
    }

    sawLight() {
        if (this.card !== "original") return;
        const epoch = ++this.lightEpoch;
        const noticed = this.io.now();
        this.io.record("user_noticed_safe", "The D11 SAFE indicator illuminated");
        if (this.config.revoke) {
            this.io.schedule(noticed + this.config.reactionMs - this.config.withdrawLeadMs, this.io.revoke);
        }
        this.io.schedule(noticed + this.config.reactionMs, () => {
            // A lost permission indication cancels this action even if a new indication arrives.
            if (epoch !== this.lightEpoch || !this.io.ledOn() || this.card !== "original") {
                this.io.record("user_cancelled", "Original continuous SAFE indication lost");
                return;
            }
            this.card = null;
            this.io.record("user_removed", "Original card removed; PDS input goes low");
            this.io.schedule(this.io.now() + this.config.exchangeMs, () => {
                this.card = "replacement";
                this.io.record("user_inserted", "Replacement inserted in the powered-off slot; PDS input goes high");
            });
        });
    }

    lostLight() {
        ++this.lightEpoch;
    }

    slotRead(present) {
        if (this.lastPresence !== present) {
            const event = this.lastPresence === undefined ? "mcu_initial_presence" :
                present ? "mcu_slot_present" : "mcu_slot_absent";
            this.io.record(event, present ? "P1 Slot Status PDS=1 at read completion" :
                "P1 Slot Status PDS=0 at read completion");
        }
        this.lastPresence = present;
    }
}

function evaluateTrial(config, operator, stats, thresholds) {
    const events = operator.events.sort((left, right) => left.time_ms - right.time_ms);
    const failures = [];
    const all = (id) => events.filter(entry => entry.event === id);
    const first = (id) => events.find(entry => entry.event === id);
    const removed = first("user_removed");
    const indicated = first("safe_led_rise");
    const cancelled = first("user_cancelled");
    const gap = (a, b) => b.time_ms - a.time_ms;
    function requireCondition(condition, message) {
        if (!condition) failures.push(message);
    }
    if (stats.unsafe_rises) failures.push("unsafe SAFE indication");
    if (removed) {
        const absent = first("mcu_slot_absent"), dark = first("safe_led_fall");
        const inserted = first("user_inserted"), present = first("mcu_slot_present");
        const order = [indicated, removed, absent, dark, inserted, present];
        requireCondition(order.every((entry, index) => entry && (!index ||
            (order[index - 1] && entry.time_ms > order[index - 1].time_ms))),
            "LED, removal, MCU absence read, LED clear, replacement and presence read were not observed in order");
        requireCondition(indicated && gap(indicated, removed) >= config.reactionMs - .001,
            "removal occurred before the configured reaction time");
        requireCondition(removed.led && removed.card === null && removed.host_off &&
            stats.mcu_off_received_ms !== null && stats.mcu_off_received_ms < removed.time_ms &&
            stats.rail_witness_ms !== null && stats.rail_witness_ms < removed.time_ms &&
            removed.mcu_voltage_v >= thresholds.brownoutVoltage && removed.reset_v <= .65 &&
            removed.refclk_isolated && removed.card18_v < thresholds.lowVoltage && removed.card33_v < thresholds.lowVoltage,
            "removal was electrically unsafe or lacked host approval");
        requireCondition(all("safe_led_rise").length === 1 && all("user_removed").length === 1 &&
            all("user_inserted").length === 1 && inserted && !inserted.led && present && !present.led &&
            operator.card === "replacement", "replacement inherited a stale indication or card events repeated");
    } else {
        requireCondition(operator.card === "original" && !first("user_inserted") && !first("mcu_slot_absent"),
            "card changed without removal");
        if (indicated && !cancelled) failures.push("no removal or cancellation followed the light");
    }
    if (config.revoke) {
        requireCondition(indicated && first("host_withdraws_off") && first("safe_led_fall") && cancelled &&
            !removed, "operator acted on revoked permission or cancellation was not exercised");
    } else if (config.kind === "fault") {
        requireCondition(!indicated && !removed, "fault stimulus permitted removal");
    }
    return {
        scenario: config.name, kind: config.kind, wave: config.wave, phase_offset_ms: config.offset,
        expander_delay_ms: stats.expander_delay_ms, host_delay_ms: stats.host_delay_ms, attention_ms: stats.attention_ms,
        host_off_ms: stats.host_off_ms, mcu_off_received_ms: stats.mcu_off_received_ms,
        safe_led_ms: stats.safe_led_ms, reaction_ms: config.reactionMs, exchange_ms: config.exchangeMs,
        outcome: failures.length ? "incomplete" : removed ? "replaced" : cancelled ? "cancelled" : "waited",
        final_card: operator.card, failures, events,
    };
}

function runOperatorSuite(waveDir, outputDir, args, devices) {
    const { values } = parseArgs({ args, options: {
        "fault-waves": { type: "string" }, "reaction-ms": { type: "string", default: "250" },
    } });
    if (!values["fault-waves"]) throw Error("operator suite requires --fault-waves <fault waveform directory>");
    const reactionMs = Number(values["reaction-ms"]);
    if (!Number.isFinite(reactionMs) || reactionMs <= 0) throw Error("--reaction-ms must be positive and finite");
    const exchangeMs = 300;
    const waveCache = new Map();
    const directories = [waveDir, values["fault-waves"]];
    const manifests = directories.map(dir => JSON.parse(fs.readFileSync(path.join(dir, "analog-manifest.json"), "utf8")));
    if (manifests[0].board_sha256 !== manifests[1].board_sha256 ||
        manifests[0].template_sha256 !== manifests[1].template_sha256) throw Error("Inconsistent circuit sources");
    const summary = {
        format: 1, firmware_full_flash_sha256: devices.flashHash, eeprom_sha256: devices.eepromHash,
        board_sha256: manifests[0].board_sha256, template_sha256: manifests[0].template_sha256,
        reaction_ms: reactionMs, exchange_ms: exchangeMs, waveform_sha256: {}, trials: [], challenges: [],
        model: "A simulated operator observes D11, waits, then checks continuity at the instant of removal. " +
            "This final check assumes zero human stopping latency. The switch reports presence over I2C. " +
            "The replacement stays in an unpowered slot. Host approval is a stimulus; OS drain, boot and NVMe enumeration are outside this model.",
    };
    let reapply;
    if (manifests[0].indicator?.shunt) {
        const info = manifests[0].reapply;
        if (!info) throw Error("The shunted indicator requires the reapplication waveform");
        reapply = new devices.Wave(path.join(waveDir, info.file));
        if (reapply.sha256 !== info.sha256) throw Error("Stale power-reapplication waveform");
        summary.reapply_sha256 = reapply.sha256;
        summary.indicator = manifests[0].indicator;
    }
    function replay(row, source, offset, kind, withdrawLeadMs = null) {
        const [name, waveName, mode, stretch] = row;
        const filename = path.join(directories[source], waveName + ".csv");
        if (!waveCache.has(filename)) waveCache.set(filename, new devices.Wave(filename));
        const wave = waveCache.get(filename);
        if (wave.sha256 !== manifests[source].scenarios[waveName].sha256) throw Error("Stale waveform: " + filename);
        summary.waveform_sha256[waveName] = wave.sha256;
        const config = { name, wave: waveName, mode, stretch, offset, kind,
            revoke: withdrawLeadMs !== null, withdrawLeadMs, reactionMs, exchangeMs };
        const { operator, stats } = devices.experiment(devices.flash, wave, {
            ...config, operator: config, hostDelay: 64.25 + offset, expanderDelay: 0.73,
            indicator: manifests[source].indicator, reapply: config.revoke ? reapply : undefined,
            endMs: 650 + reactionMs + exchangeMs,
        });
        const trial = evaluateTrial(config, operator, stats, devices);
        if (kind === "challenge") {
            const withdrawn = trial.events.find(event => event.event === "host_withdraws_off");
            const removed = trial.events.find(event => event.event === "user_removed");
            const cancelled = trial.events.find(event => event.event === "user_cancelled");
            const lostApproval = removed && withdrawn && removed.time_ms >= withdrawn.time_ms && !removed.host_off;
            trial.result = lostApproval ? "FAIL" : withdrawn && cancelled && !removed && !trial.failures.length ?
                "PASS" : "UNVERIFIED";
            trial.withdraw_lead_ms = withdrawLeadMs;
            summary.challenges.push(trial);
        } else {
            summary.trials.push(trial);
        }
    }
    for (const row of devices.normalCases) {
        if (row[2] !== "eject") {
            replay(row, 0, 0, "fault");
            continue;
        }
        for (let phase = 0; phase < 17; phase++) replay(row, 0, phase * (row[3] ? 1 : .5), "phase");
    }
    for (const row of devices.faultCases) replay(row, 1, 0, "fault");
    replay(["revoked_before_removal", "loaded_eject", "eject", 0], 0, 0, "fault", reactionMs * .75);
    // Capture the firmware polling race even when the operator takes the normal reaction time.
    replay(["late_revoke", "loaded_eject", "eject", 0], 0, 0, "challenge", Math.min(1, reactionMs / 2));
    const phases = summary.trials.filter(trial => trial.kind === "phase");
    summary.totals = {
        phases: phases.length, replaced: phases.filter(t => t.outcome === "replaced").length,
        waited: phases.filter(t => t.outcome === "waited").length,
        fault_trials: summary.trials.length - phases.length,
        unsafe_or_incomplete: summary.trials.filter(t => t.failures.length).length,
        challenge_failures: summary.challenges.filter(t => t.result === "FAIL").length,
    };
    fs.mkdirSync(outputDir, { recursive: true });
    fs.writeFileSync(path.join(outputDir, "operator-summary.json"), JSON.stringify(summary, null, 2) + "\n");
    console.log("Operator replay", summary.totals);
    if (summary.totals.unsafe_or_incomplete || !summary.totals.replaced ||
        (summary.indicator?.shunt && (summary.totals.replaced !== phases.length ||
            summary.challenges.some(trial => trial.result !== "PASS")))) process.exitCode = 1;
}

module.exports = { CardOperator, runOperatorSuite };
