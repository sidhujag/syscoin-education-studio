(() => {
  "use strict";

  const toggle = document.getElementById("sound-toggle");
  if (!toggle) return;

  const track = new Audio("./score.m4a");
  track.preload = "none";
  track.volume = 0.8;
  const chapterCount = 10;
  let enabled = false;
  let chapter = -1;

  function showState() {
    toggle.setAttribute("aria-pressed", String(enabled));
    toggle.textContent = enabled ? "Sound on" : "Sound off";
  }

  function followChapter() {
    if (!enabled || !Number.isFinite(track.duration)) return;
    const progress = window.storyProgress?.() ?? 0;
    const nextChapter = Math.min(chapterCount - 1, Math.floor(progress * chapterCount));
    if (chapter === nextChapter) return;
    chapter = nextChapter;
    const target = Math.min(track.duration - 0.2, progress * track.duration);
    if (Math.abs(track.currentTime - target) > 2) track.currentTime = target;
  }

  function stop() {
    enabled = false;
    chapter = -1;
    track.pause();
    showState();
  }

  toggle.addEventListener("click", async () => {
    if (enabled) {
      stop();
      return;
    }
    enabled = true;
    showState();
    followChapter();
    try {
      await track.play();
    } catch {
      stop();
    }
  });
  track.addEventListener("loadedmetadata", followChapter);
  track.addEventListener("ended", stop);
  addEventListener("scroll", () => requestAnimationFrame(followChapter), { passive: true });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && enabled) stop();
  });
})();
