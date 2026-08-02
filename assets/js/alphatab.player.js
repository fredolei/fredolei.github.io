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
const PROGRAM_VOLUME_OVERRIDES = {
    19: 10, // Church Organ - slightly lower volume
    0: 10,  // Acoustic Grand Piano - slightly lower volume (skipped for drum kits misusing program 0)
    53: 15, // Choir Aahs - slightly higher volume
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

    // This will now perfectly equal 0.75 for Organs, and whatever the default is for everything else
    trackVolSlider.value = track.playbackInfo.volume / 16;

    // When the user moves the slider, update the engine
    trackVolSlider.oninput = (e) => {
        api.changeTrackVolume([track], parseFloat(e.target.value));
    };

    return trackItem;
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
    api.countInVolume = countIn.classList.contains('active') ? 1 : 0;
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
};

const speedSelect = wrapper.querySelector(".at-speed-select");
speedSelect.onchange = () => {
    api.playbackSpeed = parseFloat(speedSelect.value);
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

const zoom = wrapper.querySelector(".at-controls .at-zoom select");
zoom.onchange = () => {
    api.settings.display.scale = parseInt(zoom.value) / 100;
    api.updateSettings();
    api.render();
};

const layout = wrapper.querySelector(".at-controls .at-layout select");
layout.onchange = () => {
    api.settings.display.layoutMode = layout.value === "horizontal" 
        ? alphaTab.LayoutMode.Horizontal 
        : alphaTab.LayoutMode.Page;
    api.updateSettings();
    api.render();
};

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

// alphaTab loads the MIDI (and knows the real song duration) immediately on
// page load, independent of the soundfont fetch. Without this, songEndTime
// stays 0 until real playback ticks begin, so any seek before the first
// Play press silently collapses to the start of the song.
api.midiLoaded.on((e) => {
    songEndTime = e.endTime;
});

api.playerPositionChanged.on((e) => {
    songEndTime = e.endTime;
    if (e.endTime > 0) {
        const percentage = (e.currentTime / e.endTime) * 100;
        progressBar.style.width = percentage + "%";
    }
});

progressContainer.onclick = (e) => {
    const rect = progressContainer.getBoundingClientRect();
    const clickX = e.clientX - rect.left;
    const percentage = clickX / rect.width;
    api.timePosition = percentage * songEndTime;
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
    playerIndicator.style.display = "none";
    playPause.classList.remove("disabled");
    stop.classList.remove("disabled");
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
document.addEventListener("keydown", (e) => {
    const tag = e.target && e.target.tagName;
    if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;

    if (e.code === "Space") {
        e.preventDefault();
        playPause.click();
    } else if (e.code === "ArrowLeft") {
        e.preventDefault();
        api.timePosition = Math.max(0, api.timePosition - SEEK_STEP_MS);
    } else if (e.code === "ArrowRight") {
        e.preventDefault();
        api.timePosition = Math.min(songEndTime, api.timePosition + SEEK_STEP_MS);
    }
});
