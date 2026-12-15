(function () {
  const clock = document.getElementById("clock");
  const clockDate = document.getElementById("clock-date");
  const station = document.getElementById("station");
  const service = document.getElementById("service");
  const placeTitle = document.getElementById("place-title");
  const placeSub = document.getElementById("place-sub");
  const subwayEl = document.getElementById("subway");
  const commutesEl = document.getElementById("commutes");
  const statusEl = document.getElementById("status");

  const timeFormat = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    hour: "numeric",
    minute: "2-digit",
  });
  const dateFormat = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    weekday: "long",
    month: "long",
    day: "numeric",
  });

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function renderClock() {
    const now = new Date();
    clock.textContent = timeFormat.format(now);
    clockDate.textContent = dateFormat.format(now);
  }

  function renderService(lines) {
    service.replaceChildren();
    (lines || []).forEach(function (line) {
      const bullet = el("span", "mini", line.route);
      bullet.style.background = line.color;
      bullet.style.color = line.text_color;
      service.append(bullet);
    });
  }

  function trainRow(train) {
    const row = el("div", "train");
    const bullet = el("div", "bullet", train.route);
    bullet.style.background = train.color;
    bullet.style.color = train.text_color;
    const mins = el("div", "mins");
    const num = el("span", train.text === "Now" ? "num now" : "num", train.text);
    mins.append(num);
    if (train.unit) mins.append(el("span", "unit", train.unit));
    row.append(bullet, mins);
    return row;
  }

  function renderSubway(subway) {
    subwayEl.replaceChildren();
    const pending = subway && subway.pending;
    const failed = subway && !subway.ok && !pending;
    (subway && subway.directions ? subway.directions : []).forEach(function (direction) {
      const panel = el("section", "direction " + (direction.id || ""));
      const head = el("div", "dir-head");
      head.append(el("h2", null, direction.label || ""));
      head.append(el("p", "bound", "bound"));
      const list = el("div", "trains");
      const trains = direction.trains || [];
      if (!trains.length) {
        let message = "No trains on the way";
        let warn = false;
        if (pending) message = "Checking the N and W…";
        else if (failed && subway.error) {
          message = subway.error;
          warn = true;
        }
        list.append(el("p", warn ? "empty warn" : "empty", message));
      } else {
        trains.forEach(function (train) {
          list.append(trainRow(train));
        });
      }
      panel.append(head, list);
      subwayEl.append(panel);
    });
  }

  function renderCommute(card) {
    const article = el("article", "card");
    article.append(el("p", "card-mode", card.mode === "DRIVE" ? "Drive" : "Transit"));
    article.append(el("h3", "card-label", card.label || ""));
    if (card.detail) article.append(el("p", "card-detail", card.detail));
    if (card.pending) {
      article.append(el("p", "card-wait", "Looking up…"));
      return article;
    }
    if (card.quiet || (!card.ok && !card.error && card.note)) {
      article.append(el("p", "card-quiet", card.note));
      return article;
    }
    if (!card.ok) {
      article.append(el("p", "card-error", card.error || "Route unavailable"));
      return article;
    }
    const mins = el("p", "card-mins");
    mins.append(el("span", "num", String(card.minutes)));
    mins.append(el("span", "unit", "min"));
    article.append(mins);
    if (card.summary) article.append(el("p", "card-summary", card.summary));
    const times = [];
    if (card.mode !== "DRIVE" && card.depart) times.push("Leave " + card.depart);
    if (card.arrive) times.push("Arrive " + card.arrive);
    if (times.length) article.append(el("p", "card-times", times.join(" · ")));
    if (card.note) article.append(el("p", "card-note", card.note));
    if (card.updated_at) article.append(el("p", "card-updated", "Updated " + card.updated_at));
    return article;
  }

  function renderStatus(data) {
    const bits = [];
    const subway = data.subway || {};
    if (subway.updated_at) bits.push("Subway " + subway.updated_at);
    if (subway.stale && subway.error) bits.push(subway.error);
    if (data.routes_quiet && data.quiet_resume) {
      bits.push("Routes resume at " + data.quiet_resume);
    }
    statusEl.textContent = bits.join(" · ");
    statusEl.className = subway.stale && subway.error ? "status warn" : "status";
  }

  function render(data) {
    if (!data) return;
    if (data.station) station.textContent = data.station;
    if (data.place) {
      placeTitle.textContent = data.place.title || "";
      placeSub.textContent = data.place.subtitle || "";
    }
    renderService(data.service);
    renderSubway(data.subway);
    commutesEl.replaceChildren();
    (data.commutes || []).forEach(function (card) {
      commutesEl.append(renderCommute(card));
    });
    renderStatus(data);
  }

  function readBoot() {
    const node = document.getElementById("boot");
    if (!node) return null;
    const text = (node.textContent || "").trim();
    if (!text) return null;
    try {
      return JSON.parse(text);
    } catch (err) {
      return null;
    }
  }

  let pollMs = 30000;
  let timer = null;

  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(pull, pollMs);
  }

  function pull() {
    fetch("/api/board", { cache: "no-store" })
      .then(function (response) {
        if (!response.ok) throw new Error(String(response.status));
        return response.json();
      })
      .then(function (data) {
        render(data);
        pollMs = Math.max(5, Number(data.poll_seconds) || 30) * 1000;
      })
      .catch(function () {
        statusEl.textContent = "Can't reach the sign server. Retrying…";
        statusEl.className = "status warn";
      })
      .finally(schedule);
  }

  renderClock();
  setInterval(renderClock, 1000);
  const boot = readBoot();
  if (boot) render(boot);
  pull();
})();
