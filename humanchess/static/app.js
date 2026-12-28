import { Chessground } from "/static/vendor/chessground.min.js";
import { Chess, DEFAULT_POSITION } from "/static/vendor/chess.js";

const $ = (id) => document.getElementById(id);
const MARKS = { "зевок": "??", "ошибка": "?", "неточность": "?!" };
const RESULTS = { win: "Победа", loss: "Поражение", draw: "Ничья" };
const TIME_CLASSES = { bullet: "пуля", blitz: "блиц", rapid: "рапид", daily: "по переписке",
  ultraBullet: "ультрапуля", classical: "классика", correspondence: "по переписке" };
const PLATFORMS = { chesscom: "Chess.com", lichess: "Lichess" };
const LICHESS_LIMIT = 200;

let startFen = DEFAULT_POSITION;
let line = [];       // ходы на доске (UCI)
let ply = 0;         // сколько из них сделано
let report = null;   // разбор открытой партии
let pgn = null;
let orientation = "white";
let positionId = 0;  // отбрасываем ответы на устаревшие запросы
let gameId = 0;
let monthId = 0;
let currentUser = null;
let config = { logins: [] };
let platform = null;

async function api(path, { method = "GET", body } = {}) {
  let response;
  try {
    response = await fetch(path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body && JSON.stringify(body),
    });
  } catch {
    throw new Error("Сервер не отвечает");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : `Ошибка ${response.status}`);
  }
  return data;
}

function el(tag, className = "", text = "") {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

// --- Доска -----------------------------------------------------------------

const ground = Chessground($("board"), {
  movable: { free: false, showDests: true, events: { after: onBoardMove } },
  premovable: { enabled: false },
  drawable: { brushes: {
    green: { key: "g", color: "#15781B", opacity: 0.8, lineWidth: 10 },
    blue: { key: "b", color: "#003088", opacity: 0.8, lineWidth: 10 },
    red: { key: "r", color: "#882020", opacity: 0.8, lineWidth: 10 },
    yellow: { key: "y", color: "#e68f00", opacity: 0.8, lineWidth: 10 },
  } },
});

function toMove(uci) {
  return { from: uci.slice(0, 2), to: uci.slice(2, 4), promotion: uci[4] };
}

function positionAt(count) {
  const chess = new Chess(startFen);
  for (const uci of line.slice(0, count)) chess.move(toMove(uci));
  return chess;
}

const color = (chess) => (chess.turn() === "w" ? "white" : "black");

async function onBoardMove(from, to) {
  const chess = positionAt(ply);
  const promotes = chess.moves({ square: from, verbose: true }).some((m) => m.to === to && m.promotion);
  const piece = promotes ? await askPromotion(color(chess)) : "";
  if (piece === null) return render();
  play(from + to + piece);
}

function askPromotion(side) {
  const box = $("promotion");
  const names = { q: "queen", r: "rook", b: "bishop", n: "knight" };
  return new Promise((resolve) => {
    const done = (value) => {
      box.hidden = true;
      box.onclick = null;
      resolve(value);
    };
    box.className = "cg-wrap";
    box.style.position = "absolute";
    box.replaceChildren(...Object.entries(names).map(([letter, name]) => {
      const button = el("button");
      button.setAttribute("aria-label", name);
      button.append(el("piece", `${name} ${side}`));
      button.onclick = (event) => { event.stopPropagation(); done(letter); };
      return button;
    }));
    box.onclick = () => done(null);
    box.hidden = false;
    box.firstChild.focus();
  });
}

function play(uci) {
  if (line[ply] !== uci) line = [...line.slice(0, ply), uci];
  go(ply + 1);
}

function go(target) {
  if (!$("promotion").hidden) $("promotion").click();
  ply = Math.max(0, Math.min(line.length, target));
  render();
}

const mainLine = () => (report ? report.moves.map((m) => m.played_uci) : []);

/** Данные разбора для текущей позиции, если она встречалась в партии. */
function reportedMove() {
  const main = mainLine();
  const onMain = line.slice(0, ply).every((uci, i) => uci === main[i]);
  return report && onMain ? report.moves[ply] : null;
}

function render() {
  const chess = positionAt(ply);
  const dests = new Map();
  for (const m of chess.moves({ verbose: true })) {
    dests.set(m.from, [...(dests.get(m.from) ?? []), m.to]);
  }
  const last = line[ply - 1];
  ground.set({
    fen: chess.fen(),
    orientation,
    turnColor: color(chess),
    lastMove: last ? [last.slice(0, 2), last.slice(2, 4)] : undefined,
    check: chess.isCheck(),
    movable: { color: color(chess), dests },
  });
  renderPlayers();
  renderMoves();
  $("first").disabled = $("prev").disabled = ply === 0;
  $("next").disabled = $("last").disabled = ply === line.length;
  $("back-to-game").hidden = !report || line.join() === mainLine().join();
  updateHints(chess);
}

function renderPlayers() {
  for (const [id, side] of [["player-bottom", orientation],
    ["player-top", orientation === "white" ? "black" : "white"]]) {
    const known = report && report[side] !== "?";
    const name = known ? report[side] : side === "white" ? "Белые" : "Чёрные";
    $(id).replaceChildren(name + " ", el("span", "", report ? String(report[`${side}_elo`]) : ""));
  }
}

function renderMoves() {
  const chess = new Chess(startFen);
  const main = mainLine();
  let onMain = true;
  const nodes = [];
  line.forEach((uci, i) => {
    onMain &&= uci === main[i];
    if (chess.turn() === "w" || i === 0) {
      nodes.push(el("b", "", `${chess.moveNumber()}.`));
      if (chess.turn() === "b") nodes.push(el("span", "", "…"));
    }
    const button = el("button", i === ply - 1 ? "current" : "", chess.move(toMove(uci)).san);
    const mark = onMain && report.moves[i].mark;
    if (mark) {
      const sign = el("span", `mark mark-${mark}`, ` ${MARKS[mark]}`);
      sign.title = mark;
      button.append(sign);
    }
    button.onclick = () => go(i + 1);
    nodes.push(button);
  });
  const box = $("moves");
  box.replaceChildren(...nodes);
  const current = box.querySelector(".current");
  if (current) {
    box.scrollTop = current.offsetTop - box.offsetTop - box.clientHeight / 2;
  }
}

// --- Человеческие ходы -----------------------------------------------------

function selectedElo() {
  return $("elo").value ? Number($("elo").value) : null;
}

async function updateHints(chess) {
  const id = ++positionId;
  ground.setAutoShapes([]);
  const known = reportedMove();
  if (known) return showHints(known.human_moves, known);
  if (chess.isGameOver()) {
    $("hints").replaceChildren(el("p", "muted", chess.isCheckmate() ? "Мат" : "Ничья"));
    $("engine").textContent = "";
    return;
  }
  const elos = report ? [report.white_elo, report.black_elo] : [1500, 1500];
  if (chess.turn() === "b") elos.reverse();
  const [elo, opponent] = elos.map((e) => Math.max(600, Math.min(3000, selectedElo() ?? e)));
  try {
    const { moves } = await api("/move", { method: "POST", body: {
      fen: startFen, moves: line.slice(0, ply), elo, opponent_elo: opponent, top: 3 } });
    if (id === positionId) showHints(moves);
  } catch (error) {
    if (id !== positionId) return;
    $("hints").replaceChildren(el("p", "muted", error.message));
    $("engine").textContent = "";
  }
}

function showHints(moves, known) {
  $("hints").replaceChildren(...moves.map((m) => {
    const percent = Math.round(m.probability * 100);
    const button = el("button", "hint");
    const bar = el("i");
    bar.style.width = `${percent}%`;
    button.append(bar, el("span", "", m.san), el("span", "", `${percent}%`));
    button.onclick = () => play(m.uci);
    return button;
  }));
  const shapes = [];
  const arrow = (uci, brush) => shapes.push({ orig: uci.slice(0, 2), dest: uci.slice(2, 4), brush });
  if (moves[0]) arrow(moves[0].uci, "green");
  let text = "";
  if (known) {
    text = `В партии: ${known.played} (${Math.round(known.played_probability * 100)}%)`;
    if (known.best_move) {
      text += `. Сильнейший по Stockfish: ${known.best_move}`;
      if (known.best_uci !== moves[0]?.uci) arrow(known.best_uci, "blue");
    }
  }
  $("engine").textContent = text;
  ground.setAutoShapes(shapes);
}

// --- Партия ----------------------------------------------------------------

async function openGame(newPgn, side = "white") {
  const id = ++gameId;
  $("status").textContent = "Разбираю партию…";
  const elo = selectedElo();
  const body = { pgn: newPgn, white_elo: elo, black_elo: elo };
  try {
    const first = await api("/analyze", { method: "POST", body });
    if (id !== gameId) return;
    const samePgn = pgn === newPgn;
    report = first;
    pgn = newPgn;
    if (!samePgn) {
      startFen = report.start_fen;
      line = mainLine();
      ply = 0;
      orientation = side;
    }
    render();
    $("status").textContent = "Stockfish ищет ошибки…";
    const full = await api("/analyze", { method: "POST", body: { ...body, stockfish: true } });
    if (id !== gameId) return;
    report = full;
    render();
    $("status").textContent = `Модель угадала ${Math.round(report.match_rate * 100)}% ходов партии`;
  } catch (error) {
    if (id === gameId) $("status").textContent = error.message;
  }
}

function reset() {
  gameId++;
  report = pgn = null;
  startFen = DEFAULT_POSITION;
  line = [];
  ply = 0;
  $("status").textContent = "";
  document.querySelector(".game.current")?.classList.remove("current");
  render();
}

// --- Профиль ---------------------------------------------------------------

const LOGIN_ERRORS = { cancelled: "Вход отменён.", failed: "Не удалось войти, попробуйте ещё раз." };

function showLoginButtons() {
  for (const name of Object.keys(PLATFORMS)) {
    $(`${name}-login`).hidden = !config.logins.includes(name) || Boolean(currentUser);
  }
}

function showUser(user) {
  currentUser = user;
  showLoginButtons();
  $("google-button").hidden = Boolean(user);
  $("logout").hidden = !user;
  $("user-name").textContent = user?.name ?? "";
  $("login-hint").hidden = Boolean(user);
  $("profile").hidden = !user;
  monthId++;
  if (user) showPlatform(platform ?? (user.lichess && !user.chesscom ? "lichess" : "chesscom"));
}

function showPlatform(name) {
  platform = name;
  monthId++;
  for (const tab of document.querySelectorAll(".tabs button")) {
    tab.setAttribute("aria-pressed", tab.dataset.platform === name);
  }
  const username = currentUser[name];
  const canLogin = config.logins.includes(name);
  $("link-account").hidden = Boolean(username) || !canLogin;
  $("link-account").href = `/auth/${name}`;
  $("link-account").textContent = `Подключить ${PLATFORMS[name]}`;
  $("chesscom-form").hidden = name !== "chesscom" || currentUser.chesscom_verified;
  $("chesscom").value = currentUser.chesscom ?? "";
  $("month").hidden = true;
  $("games").replaceChildren();
  $("games-status").textContent = username ? ""
    : name === "chesscom" && !canLogin ? "Укажите свой ник, чтобы увидеть партии"
      : "Подключите аккаунт, чтобы увидеть партии";
  if (username) loadMonths();
}

async function loadMonths() {
  const id = ++monthId;
  $("games-status").textContent = "Загружаю партии…";
  try {
    const months = await api(`/api/${platform}/months`);
    if (id !== monthId) return;
    $("month").replaceChildren(...months.map((value) => {
      const [year, month] = value.split("/").map(Number);
      const name = new Date(year, month - 1).toLocaleDateString("ru", { month: "long", year: "numeric" });
      const option = el("option", "", name);
      option.value = value;
      return option;
    }));
    $("month").hidden = !months.length;
    if (months.length) await loadGames();
    else $("games-status").textContent = "Партий пока нет";
  } catch (error) {
    if (id === monthId) $("games-status").textContent = error.message;
  }
}

async function loadGames() {
  const id = ++monthId;
  $("games").replaceChildren();
  $("games-status").textContent = "Загружаю партии…";
  try {
    const games = await api(`/api/${platform}/games/${$("month").value}`);
    if (id !== monthId) return;
    $("games").replaceChildren(...games.map(gameButton));
    $("games-status").textContent = platform === "lichess" && games.length >= LICHESS_LIMIT
      ? `Показаны последние ${games.length} партий месяца` : `Партий за месяц: ${games.length}`;
  } catch (error) {
    if (id === monthId) $("games-status").textContent = error.message;
  }
}

function gameButton(game) {
  const opponent = game.color === "white" ? "black" : "white";
  const button = el("button", `game ${game.result}`);
  const date = new Date(game.end_time * 1000).toLocaleDateString("ru", { day: "numeric", month: "short" });
  button.append(
    el("span", "", `${game[opponent]} (${game[`${opponent}_elo`] ?? "?"})`),
    el("span", "", RESULTS[game.result]),
    el("small", "", TIME_CLASSES[game.time_class] ?? game.time_class),
    el("small", "", date),
  );
  button.onclick = () => {
    document.querySelector(".game.current")?.classList.remove("current");
    button.classList.add("current");
    openGame(game.pgn, game.color);
  };
  return button;
}

function setupGoogle() {
  const clientId = config.google_client_id;
  $("login-hint").textContent = "Войдите, чтобы открыть историю партий.";
  if (!clientId) return;
  const script = document.createElement("script");
  script.src = "https://accounts.google.com/gsi/client";
  script.onerror = () => { $("login-hint").textContent = "Не удалось загрузить вход Google."; };
  script.onload = () => {
    google.accounts.id.initialize({
      client_id: clientId,
      callback: async ({ credential }) => {
        try {
          showUser(await api("/api/login", { method: "POST", body: { credential } }));
        } catch (error) {
          $("login-hint").textContent = error.message;
        }
      },
    });
    google.accounts.id.renderButton($("google-button"), { theme: "filled_black", locale: "ru" });
  };
  document.head.append(script);
}

// --- События ---------------------------------------------------------------

$("elo").append(new Option("по партии", ""));
for (let elo = 800; elo <= 2600; elo += 200) $("elo").append(new Option(elo, elo));
$("elo").onchange = () => (pgn ? openGame(pgn) : render());
$("first").onclick = () => go(0);
$("prev").onclick = () => go(ply - 1);
$("next").onclick = () => go(ply + 1);
$("last").onclick = () => go(line.length);
$("flip").onclick = () => { orientation = orientation === "white" ? "black" : "white"; render(); };
$("reset").onclick = reset;
$("back-to-game").onclick = () => {
  const main = mainLine();
  let common = 0;
  while (common < ply && line[common] === main[common]) common++;
  line = main;
  go(common);
};
$("month").onchange = loadGames;
$("pgn-form").onsubmit = (event) => { event.preventDefault(); openGame($("pgn").value); };
$("chesscom-form").onsubmit = async (event) => {
  event.preventDefault();
  $("games-status").textContent = "Проверяю ник…";
  try {
    showUser(await api("/api/me/chesscom", { method: "PUT", body: { username: $("chesscom").value } }));
  } catch (error) {
    $("games-status").textContent = error.message;
  }
};
$("logout").onclick = async () => {
  await api("/api/logout", { method: "POST" }).catch(() => {});
  globalThis.google?.accounts.id.disableAutoSelect();
  showUser(null);
};
document.addEventListener("keydown", (event) => {
  if (event.target.closest("input, textarea, select")) return;
  if (event.key === "ArrowLeft") go(ply - 1);
  if (event.key === "ArrowRight") go(ply + 1);
});

for (const tab of document.querySelectorAll(".tabs button")) {
  tab.onclick = () => showPlatform(tab.dataset.platform);
}

async function init() {
  render();
  const params = new URLSearchParams(location.search);
  if (params.get("platform") in PLATFORMS) platform = params.get("platform");
  const loginError = LOGIN_ERRORS[params.get("login")];
  $("login-error").textContent = loginError ?? "";
  $("login-error").hidden = !loginError;
  if (location.search) history.replaceState(null, "", "/");
  try {
    config = await api("/api/config");
    setupGoogle();
  } catch (error) {
    $("login-hint").textContent = error.message;
  }
  showUser(await api("/api/me").catch(() => null));
}
init();
