// initialize alphatab
const wrapper = document.querySelector(".at-wrap");
const main = wrapper.querySelector(".at-main");
const alphaTabWrapper = document.getElementById("alphaTabWrapper");
const filePath = alphaTabWrapper.dataset.tabFile;
const soundFontPath = alphaTabWrapper.dataset.soundfont;

// Soundfont is loaded lazily (see playPause.onclick below) so viewing a tab
// doesn't force every visitor to download it.
const settings = {
    file: filePath,
    player: {
        enablePlayer: true,
        scrollElement: wrapper.querySelector('.at-viewport')
    },
};
const api = new alphaTab.AlphaTabApi(main, settings);

// Player preferences persisted across pages. Song-specific state (transpose,
// per-track mute/solo/volume, loop) is deliberately excluded - carrying it
// between songs would be wrong, not convenient.
const PREFS_KEY = "tabPlayerPrefs";
const PREF_DEFAULTS = {
    speed: 1,
    zoom: 100,
    layout: "page",
    countIn: false,
    metronome: false,
};

function loadPrefs() {
    try {
        const raw = window.localStorage.getItem(PREFS_KEY);
        if (!raw) return { ...PREF_DEFAULTS };
        return { ...PREF_DEFAULTS, ...JSON.parse(raw) };
    } catch (e) {
        // Private browsing, disabled storage, or corrupt JSON.
        return { ...PREF_DEFAULTS };
    }
}

function savePrefs(patch) {
    try {
        const merged = { ...loadPrefs(), ...patch };
        window.localStorage.setItem(PREFS_KEY, JSON.stringify(merged));
    } catch (e) {
        // Persisting preferences is best-effort; never break playback over it.
    }
}

// overlay logic
const overlay = wrapper.querySelector(".at-overlay");
const overlayContent = wrapper.querySelector(".at-overlay-content");
const overlayDefaultText = overlayContent.innerText;

api.renderStarted.on(() => {
    overlayContent.innerText = overlayDefaultText;
    overlay.style.display = "flex";
});
api.renderFinished.on(() => {
    overlay.style.display = "none";
});
api.error.on((error) => {
    console.error("alphaTab error:", error);
    overlayContent.innerText = "Failed to load this tab. Please try again later.";
    overlay.style.display = "flex";
    // Allow retrying (e.g. a failed on-demand soundfont fetch) instead of getting stuck disabled.
    soundFontRequested = false;
    autoPlayOnReady = false;
    playPause.classList.remove("disabled");
    playerIndicator.style.display = "none";
});

// Icon assigned based on track name keywords, falling back to GM program ID ranges.
// Font Awesome has no distinct bass-guitar glyph, so bass reuses the guitar icon.
const ICON_BY_KEYWORD = [
    ["guitar", "fas fa-guitar"],
    ["bass", "fas fa-guitar"],
    ["drum", "fas fa-drum"],
    ["percussion", "fas fa-drum"],
    ["piano", "fas fa-keyboard"],
    ["keyboard", "fas fa-keyboard"],
    ["vocal", "fas fa-microphone"],
    ["voice", "fas fa-microphone"],
];
const ICON_BY_PROGRAM_RANGE = [
    [0, 7, "fas fa-keyboard"],
    [24, 31, "fas fa-guitar"],
    [32, 39, "fas fa-guitar"], // GM programs 32-39 are literally the "Bass" family
];
const DEFAULT_TRACK_ICON = "fas fa-music";

function getTrackIcon(track) {
    const name = track.name.toLowerCase();
    for (const [keyword, iconClass] of ICON_BY_KEYWORD) {
        if (name.includes(keyword)) return iconClass;
    }
    if (track.programId !== undefined) {
        for (const [min, max, iconClass] of ICON_BY_PROGRAM_RANGE) {
            if (track.programId >= min && track.programId <= max) return iconClass;
        }
    }
    return DEFAULT_TRACK_ICON;
}

// Per-instrument volume overrides, keyed by GM program ID.
// Swap ideas kept for reference: 19 -> 16 (Hammond Organ), 53 -> 68 (Oboe).
// These are calibrated against the JNSGM bank, which assets/soundfonts/tabs.sf2
// is a preset-trimmed copy of - the retained sample data is byte-identical to the
// original font.sf2, so these values remain correct.
const PROGRAM_VOLUME_OVERRIDES = {
    19: 10, // Church Organ - slightly lower volume
    0: 10,  // Acoustic Grand Piano - slightly lower volume (skipped for drum kits misusing program 0)
    53: 15, // Voice Oohs - slightly higher volume
};

function applyVolumeOverride(track) {
    const program = track.playbackInfo.program;
    if (program === 0 && track.name.toLowerCase().includes("drum")) return;
    if (program in PROGRAM_VOLUME_OVERRIDES) {
        track.playbackInfo.volume = PROGRAM_VOLUME_OVERRIDES[program];
    }
}

// Global transpose (all tracks at once), e.g. to simulate a capo or alternate tuning.
// Tab fret numbers stay as written; this shifts the actual playback/notation pitch.
let globalTranspose = 0;
const transposeValue = wrapper.querySelector(".at-transpose-value");
const transposeDown = wrapper.querySelector(".at-transpose-down");
const transposeUp = wrapper.querySelector(".at-transpose-up");

function setGlobalTranspose(semitones) {
    globalTranspose = Math.max(-12, Math.min(12, semitones));
    transposeValue.innerText = globalTranspose > 0 ? `+${globalTranspose}` : `${globalTranspose}`;
    api.settings.notation.transpositionPitches.fill(globalTranspose);
    api.updateSettings();
    api.render();
    api.loadMidiForScore();
}

transposeDown.onclick = () => setGlobalTranspose(globalTranspose - 1);
transposeUp.onclick = () => setGlobalTranspose(globalTranspose + 1);

// Volume-automation state. Declared before createTrackItem because its
// volume-slider handler closes over automationDisabled.
const AUTOMATION_URL = "/assets/tabs/automations.json";
let trackAutomation = [];          // [{track, index, base, own}]
let masterAutomation = null;       // {initial, points} from <MasterTrack>
let pendingAutomation = null;      // raw JSON entry, awaiting a usable tick cache
let automationScore = null;
let lastMasterShown = null;

// Guitar Pro stores a fader POSITION, not an amplitude, and mixer faders use a
// cubic taper - so gain = position^3. Verified against the real thing: SYW/09's
// first fade goes 0.795 -> 0.400, which is only -6 dB read linearly but -17.9 dB
// cubed, and Guitar Pro shows about -18 dB there.
const AUTOMATION_TAPER = 3;
const automationDisabled = new Set();  // track indices the user has taken over

// implement track selector
const trackTemplate = document.querySelector("#at-track-template");

function createTrackItem(track) {
    const trackItem = trackTemplate.content.cloneNode(true).firstElementChild;
    const icon = trackItem.querySelector(".at-track-icon i");
    icon.className = getTrackIcon(track);

    trackItem.querySelector(".at-track-name").innerText = track.name;
    trackItem.track = track;

    // Track Selection Click
    trackItem.onclick = (e) => {
        e.stopPropagation();
        document.querySelectorAll('.at-track').forEach(el => el.classList.remove('active'));
        trackItem.classList.add('active');
        api.renderTracks([track]);
    };

    // Mute Button
    const muteBtn = trackItem.querySelector(".at-track-mute");
    muteBtn.onclick = (e) => {
        e.stopPropagation();
        const isMuted = !muteBtn.classList.contains("active");
        muteBtn.classList.toggle("active");
        api.changeTrackMute([track], isMuted);
    };

    // Solo Button
    const soloBtn = trackItem.querySelector(".at-track-solo");
    soloBtn.onclick = (e) => {
        e.stopPropagation();
        const isSolo = !soloBtn.classList.contains("active");
        soloBtn.classList.toggle("active");
        api.changeTrackSolo([track], isSolo);
    };

    // volume
    const trackVolSlider = trackItem.querySelector(".at-track-volume-slider");
    const trackVolContainer = trackItem.querySelector(".at-track-volume");

    // Prevent clicking the slider from selecting the track
    trackVolContainer.onclick = (e) => e.stopPropagation();
    trackVolSlider.onclick = (e) => e.stopPropagation();

    // alphaTab track volume is 0-16; the slider is 0-1. This reflects the track's
    // level after PROGRAM_VOLUME_OVERRIDES has been applied, which is also the
    // base that .gp volume automation is scaled against.
    trackVolSlider.value = track.playbackInfo.volume / 16;

    // When the user moves the slider, update the engine. Taking manual control
    // also switches this track's .gp volume automation off for the rest of the
    // session - otherwise the next automation point would silently undo the
    // adjustment mid-playback.
    trackVolSlider.oninput = (e) => {
        automationDisabled.add(track.index);
        api.changeTrackVolume([track], parseFloat(e.target.value));
    };

    return trackItem;
}

// ---------------------------------------------------------------------------
// Volume automation from the .gp mixer.
//
// Guitar Pro stores mixer moves as DSPParam_12 entries inside each track's
// <ChannelStrip>, which alphaTab does not import at all - they are silently
// dropped. bin/extract-automations.py lifts them into a JSON sidecar at build
// time and we apply them here.
//
// Automation is RELATIVE, not absolute: we scale each track's base volume by
// (value / initial), so PROGRAM_VOLUME_OVERRIDES still decides how loud a
// track sits while the .gp automation supplies the shape of the move. For a
// track with no override the base already equals the .gp mixer setting, so the
// ratio collapses to the absolute value the file asked for.
//
// Master volume lives on <MasterTrack> as DSPParam_00 and multiplies every
// track, so a song can have master moves with no per-track moves at all
// (TJ/SYW/09 is exactly that case).
//
// Pan (DSPParam_11 per track, DSPParam_01 on master) is deliberately not
// handled: alphaTab 1.6.3 exposes no balance API, so there is nothing to
// apply it to.
// ---------------------------------------------------------------------------

function tabKey() {
    // "/assets/tabs/MM/02.gp" -> "MM/02.gp"
    const marker = "/assets/tabs/";
    const i = filePath.indexOf(marker);
    return i < 0 ? null : filePath.slice(i + marker.length);
}

// MasterBar.start is documented as midi ticks but alphaTab never assigns it -
// it stays 0, so computing positions from it put every automation point at
// tick 0 and nothing ever moved. The real mapping lives in the tick cache,
// which only exists once the MIDI has been generated.
const TICKS_PER_QUARTER = 960;

function masterBarStart(bar) {
    const cache = api.tickCache;
    if (!cache || !cache.getMasterBarStart) return null;
    return cache.getMasterBarStart(bar);
}

function masterBarDuration(bar) {
    // 4/4 -> 4 quarters; 12/8 -> 6 quarters. Denominator is the note value.
    const numerator = bar.timeSignatureNumerator || 4;
    const denominator = bar.timeSignatureDenominator || 4;
    return TICKS_PER_QUARTER * 4 * (numerator / denominator);
}

function barTick(score, barIndex, positionInBar) {
    const bars = score.masterBars;
    if (!bars || barIndex >= bars.length) return null;
    const bar = bars[barIndex];
    const start = masterBarStart(bar);
    if (start === null) return null;
    let duration;
    if (barIndex + 1 < bars.length) {
        const nextStart = masterBarStart(bars[barIndex + 1]);
        duration = nextStart > start ? nextStart - start : masterBarDuration(bar);
    } else {
        duration = masterBarDuration(bar);
    }
    return start + duration * positionInBar;
}

function toTickPoints(score, points) {
    return points
        .map((p) => ({ tick: barTick(score, p.bar, p.pos), value: p.value, linear: p.linear }))
        .filter((p) => p.tick !== null)
        .sort((a, b) => a.tick - b.tick);
}

function buildAutomation(score, entry) {
    trackAutomation = [];
    masterAutomation = null;

    if (entry.master && entry.master.initial > 0) {
        const points = toTickPoints(score, entry.master.points);
        if (points.length >= 2) {
            masterAutomation = { initial: entry.master.initial, points: points };
        }
    }

    const perTrack = new Map();
    for (const t of entry.tracks || []) {
        if (!score.tracks[t.index] || !t.initial) continue;
        const points = toTickPoints(score, t.points);
        if (points.length < 2) continue;
        perTrack.set(t.index, { initial: t.initial, points: points });
    }

    // Master volume scales EVERY track, so when it is automated we must track
    // all of them - not just the ones with their own moves.
    if (!masterAutomation && perTrack.size === 0) return;
    score.tracks.forEach((track, index) => {
        const own = perTrack.get(index);
        if (!masterAutomation && !own) return;
        trackAutomation.push({
            track: track,
            index: index,
            base: track.playbackInfo.volume / 16,
            own: own || null,
            lastApplied: null,
        });
    });
}

function automationValueAt(points, tick) {
    if (tick <= points[0].tick) return points[0].value;
    for (let i = 1; i < points.length; i++) {
        if (tick > points[i].tick) continue;
        const from = points[i - 1];
        const to = points[i];
        // The `linear` flag belongs to the segment LEAVING a point, not entering
        // it. TJ/SYW/07 proves it: bar 115 (linear=true) -> bar 119 (linear=false)
        // is a 4-bar fade in Guitar Pro, but reading the flag off the target point
        // held the level and then stepped down abruptly at the very end.
        if (!from.linear || to.tick === from.tick) return from.value;
        const t = (tick - from.tick) / (to.tick - from.tick);
        return from.value + (to.value - from.value) * t;
    }
    return points[points.length - 1].value;
}

// Fader position -> relative gain, through the cubic taper.
function faderGain(position, initial) {
    if (!initial) return 1;
    return Math.pow(position / initial, AUTOMATION_TAPER);
}

function applyAutomation(tick) {
    // Master volume multiplies every track; a track's own curve multiplies on
    // top of it. Both are ratios against their own bar-0 value, so a song with
    // only master automation still moves all tracks together.
    // Interpolate in fader-position space (that is what Guitar Pro ramps), then
    // convert position -> gain through the taper.
    const masterRatio = masterAutomation
        ? faderGain(automationValueAt(masterAutomation.points, tick), masterAutomation.initial)
        : 1;

    // Live readout, so a slow fade is visible even when it is hard to hear.
    // Only touches the DOM when the whole-number percentage actually changes.
    if (masterAutomation) {
        const shown = Math.round(masterRatio * 100);
        if (shown !== lastMasterShown) {
            lastMasterShown = shown;
            const valueEl = wrapper.querySelector(".at-master-automation-value");
            if (valueEl) valueEl.innerText = shown === 100 ? "" : shown + "%";
        }
    }

    for (const entry of trackAutomation) {
        if (automationDisabled.has(entry.index)) continue;
        const ownRatio = entry.own
            ? faderGain(automationValueAt(entry.own.points, tick), entry.own.initial)
            : 1;
        const volume = Math.max(0, Math.min(1, entry.base * ownRatio * masterRatio));
        // Only push real changes; this fires on every position tick.
        if (entry.lastApplied !== null && Math.abs(volume - entry.lastApplied) < 0.005) continue;
        entry.lastApplied = volume;
        api.changeTrackVolume([entry.track], volume);
    }
}

// Flag which tracks carry automation, and whether the song has master moves.
// Guitar Pro shows automation lanes; this is the compact equivalent - a badge
// on each automated track plus one in the transport for master volume.
function updateAutomationIndicators() {
    const automated = new Set(
        trackAutomation.filter((e) => e.own).map((e) => e.index)
    );
    trackList.querySelectorAll(".at-track").forEach((item) => {
        const badge = item.querySelector(".at-track-automation");
        if (!badge || !item.track) return;
        badge.hidden = !automated.has(item.track.index);
    });
    // Master automation rides on the Transpose row, which is the other control
    // that affects every track at once.
    const masterBadge = wrapper.querySelector(".at-master-automation");
    if (masterBadge) masterBadge.hidden = masterAutomation === null;
}

function loadAutomation(score) {
    const key = tabKey();
    if (!key) return;
    fetch(AUTOMATION_URL)
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error("HTTP " + r.status))))
        .then((data) => {
            const entry = data && data[key];
            if (!entry) return;
            pendingAutomation = entry;
            automationScore = score;
            buildAutomation(score, entry);
            updateAutomationIndicators();
        })
        .catch(() => {
            // No automation is a perfectly fine state; never break playback.
        });
}

// score rendering
const trackList = wrapper.querySelector(".at-track-list");

api.scoreLoaded.on((score) => {
    // Update Song Info
    wrapper.querySelector(".at-song-title").innerText = score.title;
    wrapper.querySelector(".at-song-artist").innerText = score.artist;

    // Fully size the per-track transpose array up front: applyPitchOffsets() reads
    // every index below its length, so any unset entry would apply NaN to that track.
    api.settings.notation.transpositionPitches = new Array(score.tracks.length).fill(0);

    // generate Tracks
    trackList.innerHTML = "";
    score.tracks.forEach((track) => {
        applyVolumeOverride(track);
        trackList.appendChild(createTrackItem(track));
    });

    // Must run AFTER applyVolumeOverride: the automation is relative to each
    // track's final base volume, so reading it earlier would scale against the
    // soundfont's level instead of the override's.
    trackAutomation = [];
    masterAutomation = null;
    pendingAutomation = null;
    automationScore = null;
    automationDisabled.clear();
    updateAutomationIndicators();
    loadAutomation(score);
});

api.renderStarted.on(() => {
    const tracks = new Map();
    api.tracks.forEach((t) => tracks.set(t.index, t));
    
    const trackItems = trackList.querySelectorAll(".at-track");
    trackItems.forEach((trackItem) => {
        if (tracks.has(trackItem.track.index)) {
            trackItem.classList.add("active");
        } else {
            trackItem.classList.remove("active");
        }
    });
});

// other ui controls
const countIn = wrapper.querySelector('.at-controls .at-count-in');
countIn.onclick = () => {
    countIn.classList.toggle('active');
    const isActive = countIn.classList.contains('active');
    api.countInVolume = isActive ? 1 : 0;
    savePrefs({ countIn: isActive });
};

// Visual beat pulse: flashes in sync with the audible metronome click,
// downbeat (metronomeNumerator === 0) distinct from the other beats.
// Only active while the metronome toggle is on.
const metronome = wrapper.querySelector(".at-controls .at-metronome");
const metronomePulse = wrapper.querySelector(".at-metronome-pulse");
let metronomePulseAnimation = null;

function pulseMetronomeDot(isDownbeat) {
    // Cancel any in-flight flash first: at higher playback speeds, beats can
    // arrive faster than one flash's fade-out, and re-triggering .animate()
    // without cancelling first would stack overlapping animations.
    if (metronomePulseAnimation) {
        metronomePulseAnimation.cancel();
    }
    metronomePulseAnimation = metronomePulse.animate(
        [
            { opacity: 1, transform: isDownbeat ? "scale(1.8)" : "scale(1.2)" },
            { opacity: 0, transform: "scale(1)" }
        ],
        { duration: isDownbeat ? 220 : 150, easing: "ease-out" }
    );
}

api.midiEventsPlayed.on((e) => {
    for (const midi of e.events) {
        if (midi.isMetronome) {
            pulseMetronomeDot(midi.metronomeNumerator === 0);
        }
    }
});

metronome.onclick = () => {
    metronome.classList.toggle("active");
    const isActive = metronome.classList.contains("active");
    api.metronomeVolume = isActive ? 1 : 0;
    api.midiEventsPlayedFilter = isActive ? [alphaTab.midi.MidiEventType.AlphaTabMetronome] : [];
    if (!isActive && metronomePulseAnimation) {
        metronomePulseAnimation.cancel();
    }
    savePrefs({ metronome: isActive });
};

const speedSelect = wrapper.querySelector(".at-speed-select");
speedSelect.onchange = () => {
    api.playbackSpeed = parseFloat(speedSelect.value);
    savePrefs({ speed: parseFloat(speedSelect.value) });
};

// Looping a range is handled natively by alphaTab: dragging across notes on
// the sheet selects a range and sets api.playbackRange automatically; this
// toggle just controls whether playback repeats it (or the whole song).
const loop = wrapper.querySelector(".at-controls .at-loop");
loop.onclick = () => {
    loop.classList.toggle("active");
    api.isLooping = loop.classList.contains("active");
};

wrapper.querySelector(".at-controls .at-print").onclick = () => {
    api.print();
};

// "Copy link to here": writes the current bar into the URL and copies it.
// navigator.clipboard is unavailable on insecure origins, so fall back to a
// selectable prompt rather than failing silently.
const copyLink = wrapper.querySelector(".at-controls .at-copy-link");
copyLink.onclick = () => {
    const url = new URL(window.location.href);
    url.searchParams.set("bar", String(currentBarNumber()));
    const link = url.toString();

    const confirmCopied = () => {
        const icon = copyLink.querySelector("i");
        icon.classList.remove("fa-link");
        icon.classList.add("fa-check");
        setTimeout(() => {
            icon.classList.remove("fa-check");
            icon.classList.add("fa-link");
        }, 1200);
    };

    if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(link).then(confirmCopied, () => window.prompt("Copy this link:", link));
    } else {
        window.prompt("Copy this link:", link);
    }
};

const zoom = wrapper.querySelector(".at-controls .at-zoom select");
zoom.onchange = () => {
    api.settings.display.scale = parseInt(zoom.value) / 100;
    api.updateSettings();
    api.render();
    savePrefs({ zoom: parseInt(zoom.value) });
};

const layout = wrapper.querySelector(".at-controls .at-layout select");
layout.onchange = () => {
    api.settings.display.layoutMode = layout.value === "horizontal"
        ? alphaTab.LayoutMode.Horizontal
        : alphaTab.LayoutMode.Page;
    api.updateSettings();
    api.render();
    savePrefs({ layout: layout.value });
};

// Restore persisted preferences, updating both the alphaTab API and the
// visible controls so the UI matches the restored state.
function applyStoredPrefs() {
    const prefs = loadPrefs();

    // Match the speed option by NUMERIC value, not string. The option values are
    // zero-padded ("0.50", "0.90"), so String(0.5) === "0.5" matches nothing and
    // would leave the dropdown blank while playback was correctly at 50%.
    // Matching numerically also tolerates prefs written by earlier versions.
    const storedSpeed = parseFloat(prefs.speed);
    if (!Number.isNaN(storedSpeed)) {
        api.playbackSpeed = storedSpeed;
        const speedOption = Array.from(speedSelect.options).find(
            (option) => parseFloat(option.value) === storedSpeed
        );
        if (speedOption) speedSelect.value = speedOption.value;
    }

    zoom.value = String(prefs.zoom);
    api.settings.display.scale = prefs.zoom / 100;

    layout.value = prefs.layout;
    api.settings.display.layoutMode = prefs.layout === "horizontal"
        ? alphaTab.LayoutMode.Horizontal
        : alphaTab.LayoutMode.Page;

    if (prefs.countIn) {
        countIn.classList.add("active");
        api.countInVolume = 1;
    }
    if (prefs.metronome) {
        metronome.classList.add("active");
        api.metronomeVolume = 1;
        api.midiEventsPlayedFilter = [alphaTab.midi.MidiEventType.AlphaTabMetronome];
    }

    api.updateSettings();
    api.render();
}

// Guarded: this runs at script load, before the score has finished parsing, so
// api.render() is called with no score present. If any alphaTab version throws
// there, an unguarded call would abort the rest of this script and silently
// disable play/pause, deep-linking, the sidebar and keyboard shortcuts. Losing
// restored preferences is a far better failure than losing the whole player.
try {
    applyStoredPrefs();
} catch (e) {
    console.warn("Could not restore player preferences:", e);
}

// sidebar toggle (tap-to-expand for touch devices; hover still works via CSS)
const sidebar = wrapper.querySelector(".at-sidebar");
const sidebarToggle = wrapper.querySelector(".at-sidebar-toggle");
sidebarToggle.onclick = (e) => {
    e.stopPropagation();
    sidebar.classList.toggle("expanded");
};
document.addEventListener("click", (e) => {
    if (sidebar.classList.contains("expanded") && !sidebar.contains(e.target)) {
        sidebar.classList.remove("expanded");
    }
});

// progress bar
const progressContainer = wrapper.querySelector(".at-progress-container");
const progressBar = wrapper.querySelector(".at-progress-bar");
let songEndTime = 0;

// Deep-linking: ?bar=N jumps to a bar. Bars are 1-based to match how the
// number is read off the sheet. Seeking requires the MIDI to be loaded -
// before that alphaTab does not know the song's length and any seek
// collapses to zero - so this runs from the midiLoaded handler below.
// Remembers the tick a ?bar= deep-link seeked to, so playerReady can re-apply
// it: the seek at midiLoaded positions the cursor, but the synth does not exist
// yet, so without this the audio would start from bar 1.
let appliedBarTick = null;

function seekToBar(barNumber) {
    const score = api.score;
    if (!score || !score.masterBars || score.masterBars.length === 0) return;
    const index = Math.max(0, Math.min(score.masterBars.length - 1, barNumber - 1));
    const cache = api.tickCache;
    const tick = cache && cache.getMasterBarStart
        ? cache.getMasterBarStart(score.masterBars[index])
        : 0;
    appliedBarTick = tick;
    // Only move the real playback position once a synth exists - see the
    // progress-bar handler for why writing it early breaks the audio engine.
    if (playerIsReady) api.tickPosition = tick;
}

function currentBarNumber() {
    const score = api.score;
    if (!score || !score.masterBars) return 1;
    const tick = api.tickPosition;
    let current = 1;
    for (let i = 0; i < score.masterBars.length; i++) {
        // MasterBar.start is never assigned by alphaTab and stays 0, so reading
        // it here made "0 <= tick" always true and reported the LAST bar every
        // time. Go through the tick cache, same as seekToBar and the automation.
        const start = masterBarStart(score.masterBars[i]);
        // getMasterBarStart returns 0 for bars it does not know; beyond the
        // first bar that is indistinguishable from "unknown", so stop there
        // rather than silently walking to the end again.
        if (start === null || (i > 0 && start === 0)) break;
        if (start <= tick) current = i + 1;
        else break;
    }
    return current;
}

let pendingBarSeek = null;
const requestedBar = parseInt(new URLSearchParams(window.location.search).get("bar"), 10);
if (!Number.isNaN(requestedBar) && requestedBar > 0) {
    pendingBarSeek = requestedBar;
}

// alphaTab loads the MIDI (and knows the real song duration) immediately on
// page load, independent of the soundfont fetch. Without this, songEndTime
// stays 0 until real playback ticks begin, so any seek before the first
// Play press silently collapses to the start of the song.
api.midiLoaded.on((e) => {
    songEndTime = e.endTime;
    // api.tickCache only exists after MIDI generation, so bar->tick positions
    // resolved earlier (at scoreLoaded) were all zero. Rebuild them now.
    if (pendingAutomation && automationScore) {
        buildAutomation(automationScore, pendingAutomation);
        updateAutomationIndicators();
    }
    if (pendingBarSeek !== null) {
        seekToBar(pendingBarSeek);
        pendingBarSeek = null;
    }
});

api.playerPositionChanged.on((e) => {
    songEndTime = e.endTime;
    if (e.endTime > 0) {
        const percentage = (e.currentTime / e.endTime) * 100;
        progressBar.style.width = percentage + "%";
    }
    if (trackAutomation.length > 0) {
        applyAutomation(e.currentTick);
    }
});

// Seeking before the soundfont has loaded does not stick: there is no synth to
// seek yet, so the position is lost and pressing play produces no audio. Any
// seek made before playerReady is remembered and re-applied once the player
// exists. The cursor is still moved immediately so the UI stays responsive.
let pendingSeekTime = null;
let playerIsReady = false;

progressContainer.onclick = (e) => {
    const rect = progressContainer.getBoundingClientRect();
    const clickX = e.clientX - rect.left;
    const percentage = Math.max(0, Math.min(1, clickX / rect.width));
    const target = percentage * songEndTime;

    if (!playerIsReady) {
        // Do NOT touch api.timePosition yet. Writing a position into a synth
        // that has no soundfont loaded leaves the audio engine in a state it
        // never recovers from - playback then produces no sound at all. Just
        // remember where the user wanted to be and move the bar; playerReady
        // applies it for real.
        pendingSeekTime = target;
        progressBar.style.width = percentage * 100 + "%";
        return;
    }
    api.timePosition = target;
};

// player load
const playerIndicator = wrapper.querySelector(".at-controls .at-player-progress");
api.soundFontLoad.on((e) => {
    const percentage = Math.floor((e.loaded / e.total) * 100);
    playerIndicator.innerText = percentage + "%";
});

let soundFontRequested = false;
let autoPlayOnReady = false;

api.playerReady.on(() => {
    playerIsReady = true;
    playerIndicator.style.display = "none";
    playPause.classList.remove("disabled");
    stop.classList.remove("disabled");
    // The initial tooltip advertises the one-off soundfont download; once the
    // player is ready that is no longer what the button does.
    playPause.title = "Play / Pause (spacebar)";

    // Re-apply any seek made before the synth existed, otherwise playback would
    // start from the beginning and ignore where the user actually clicked.
    if (pendingSeekTime !== null) {
        api.timePosition = pendingSeekTime;
        pendingSeekTime = null;
    } else if (appliedBarTick !== null) {
        api.tickPosition = appliedBarTick;
        appliedBarTick = null;
    }

    // readyForPlayback resets channel volumes from playbackInfo, so drop our
    // cache and let the next position tick re-assert the automated values.
    for (const entry of trackAutomation) entry.lastApplied = null;

    if (autoPlayOnReady) {
        autoPlayOnReady = false;
        api.playPause();
    }
});

const playPause = wrapper.querySelector(".at-controls .at-player-play-pause");
const stop = wrapper.querySelector(".at-controls .at-player-stop");

playPause.onclick = (e) => {
    if (e.target.closest(".disabled")) return;
    if (!soundFontRequested) {
        // First click: fetch the soundfont on demand instead of on page load,
        // then auto-play once alphaTab reports it's ready.
        soundFontRequested = true;
        autoPlayOnReady = true;
        playPause.classList.add("disabled");
        playerIndicator.style.display = "";
        playerIndicator.innerText = "0%";
        api.loadSoundFontFromUrl(soundFontPath, false);
        return;
    }
    api.playPause();
};

stop.onclick = (e) => {
    if (!e.target.closest(".disabled")) api.stop();
};

api.playerStateChanged.on((e) => {
    // alphaTab re-asserts every channel volume from playbackInfo when the player
    // becomes ready and around state changes, which silently undoes automation.
    // Forget what we last pushed so the next position tick re-applies it.
    for (const entry of trackAutomation) entry.lastApplied = null;

    const icon = playPause.querySelector("i.fas");
    if (e.state === alphaTab.synth.PlayerState.Playing) {
        icon.classList.remove("fa-play");
        icon.classList.add("fa-pause");
    } else {
        icon.classList.remove("fa-pause");
        icon.classList.add("fa-play");
    }
});

// song timer
function formatDuration(milliseconds) {
    let seconds = milliseconds / 1000;
    const minutes = (seconds / 60) | 0;
    seconds = (seconds - minutes * 60) | 0;
    return String(minutes).padStart(2, "0") + ":" + String(seconds).padStart(2, "0");
}

const songPosition = wrapper.querySelector(".at-song-position");
let previousTime = -1;
api.playerPositionChanged.on((e) => {
    const currentSeconds = (e.currentTime / 1000) | 0;
    if (currentSeconds == previousTime) return;
    previousTime = currentSeconds;
    songPosition.innerText = formatDuration(e.currentTime) + " / " + formatDuration(e.endTime);
});

// Keyboard shortcuts: space to play/pause, left/right arrows to seek.
// Skipped while a form control (speed/zoom/layout selects, volume sliders) has focus.
const SEEK_STEP_MS = 5000;
// Capture phase: any other handler (or a focused link's default action) would
// otherwise still see the keypress. Space kept navigating to the next song
// because the nav links sit right above the sheet and hold focus after a click.
document.addEventListener("keydown", (e) => {
    const tag = e.target && e.target.tagName;
    if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
    if (e.target && e.target.isContentEditable) return;

    if (e.code === "Space") {
        e.preventDefault();
        e.stopPropagation();
        // If a link or button still holds focus - the prev/next song links sit
        // right above the sheet, so they are easy to click on the way in - the
        // browser also activates it on space and navigates away mid-practice.
        // Dropping focus first keeps space meaning "play/pause" and nothing else.
        const focused = document.activeElement;
        if (focused && focused !== document.body && typeof focused.blur === "function") {
            focused.blur();
        }
        playPause.click();
    } else if (e.code === "ArrowLeft") {
        e.preventDefault();
        e.stopPropagation();
        api.timePosition = Math.max(0, api.timePosition - SEEK_STEP_MS);
    } else if (e.code === "ArrowRight") {
        e.preventDefault();
        e.stopPropagation();
        api.timePosition = Math.min(songEndTime, api.timePosition + SEEK_STEP_MS);
    }
}, true);
