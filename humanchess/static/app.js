import { Chessground } from "/static/vendor/chessground.min.js";
import { Chess, DEFAULT_POSITION } from "/static/vendor/chess.js";

const $ = (id) => document.getElementById(id);
const MARKS = { "зевок": "??", "ошибка": "?", "неточность": "?!" };
const RESULTS = { win: "Победа", loss: "Поражение", draw: "Ничья" };
const TIME_CLASSES = { bullet: "пуля", blitz: "блиц", rapid: "рапид", ultraBullet: "ультрапуля", classical: "классика", correspondence: "по переписке" };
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
let live = null;      // идущая партия на Lichess
let training = null;  // тренировка против Maia
let search = null;    // поиск соперника, его можно прервать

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
  if (live) return sendMove(from + to + piece);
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
  if (training) maiaReply();
}

/** Чьими фигурами сейчас можно ходить. */
function movableColor(chess) {
  if (live) {
    const myTurn = !live.over && !live.sending && ply === line.length && color(chess) === live.color;
    return myTurn ? live.color : undefined;
  }
  if (training) return training.color;
  return color(chess);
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
    movable: { color: movableColor(chess), dests },
  });
  renderPlayers();
  if (live) updateClocks();
  renderMoves();
  $("first").disabled = $("prev").disabled = ply === 0;
  $("next").disabled = $("last").disabled = ply === line.length;
  $("back-to-game").hidden = !report || line.join() === mainLine().join();
  $("review").hidden = Boolean(report) || !line.length || Boolean(live && !live.over);
  updateHints(chess);
}

function playerInfo(side) {
  if (live) return [live[side].name, live[side].elo];
  if (training) return side === training.color ? ["Вы"] : ["Maia", training.elo];
  if (report) return [report[side] === "?" ? null : report[side], report[`${side}_elo`]];
  return [];
}

function renderPlayers() {
  for (const [id, side] of [["player-bottom", orientation],
    ["player-top", orientation === "white" ? "black" : "white"]]) {
    const [name, elo] = playerInfo(side);
    const title = el("div", "", `${name ?? (side === "white" ? "Белые" : "Чёрные")} `);
    title.append(el("span", "", elo ? String(elo) : ""));
    $(id).replaceChildren(title);
    if (live?.clock) {
      const clock = el("span", "clock");
      clock.dataset.side = side;
      $(id).append(clock);
    }
  }
}

/** Время на часах с поправкой на то, что прошло после последнего сообщения. */
function updateClocks() {
  for (const node of document.querySelectorAll(".clock")) {
    const { side } = node.dataset;
    const turn = positionAt(line.length).turn() === "w" ? "white" : "black";
    // Часы Lichess запускаются после первого хода каждой стороны.
    const running = !live.over && line.length >= 2 && side === turn;
    const left = Math.max(0, live.clock[side] - (running ? Date.now() - live.clock.at : 0));
    const seconds = Math.ceil(left / 1000);
    node.textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
    node.classList.toggle("running", running);
    node.classList.toggle("low", running && seconds <= 20);
  }
}
setInterval(() => live && updateClocks(), 200);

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
  if (live && !live.over) return showNote("Идёт партия на Lichess, подсказки отключены");
  if (!$("show-hints").checked) return showNote("Подсказки выключены");
  const known = reportedMove();
  if (known) return showHints(known.human_moves, known);
  if (chess.isGameOver()) {
    return showNote(chess.isCheckmate() ? "Мат" : "Ничья");
  }
  if (training && color(chess) !== training.color) return showNote("Ход Maia");
  const base = training?.elo ?? 1500;
  const elos = report ? [report.white_elo, report.black_elo] : [base, base];
  if (chess.turn() === "b") elos.reverse();
  const [elo, opponent] = elos.map((e) => Math.max(600, Math.min(3000, selectedElo() ?? e)));
  try {
    const { moves } = await api("/move", { method: "POST", body: {
      fen: startFen, moves: line.slice(0, ply), elo, opponent_elo: opponent, top: 3 } });
    if (id === positionId) showHints(moves);
  } catch (error) {
    if (id === positionId) showNote(error.message);
  }
}

function showNote(text) {
  $("hints").replaceChildren(el("p", "muted", text));
  $("engine").textContent = "";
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

/** Во время партии на Lichess доска занята. */
function busy() {
  if (!search && !(live && !live.over)) return false;
  $("play-status").textContent = search ? "Сначала отмените поиск" : "Сначала закончите партию";
  return true;
}

async function openGame(newPgn, side = "white") {
  if (busy()) return;
  const review = live || training;
  live = training = null;
  if (review) showPlayControls();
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
  if (busy()) return;
  live = training = null;
  showPlayControls();
  $("play-status").textContent = "";
  clearBoard();
}

function clearBoard() {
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

function showUser(user) {
  currentUser = user;
  $("lichess-login").hidden = Boolean(user);
  $("google-button").hidden = Boolean(user);
  $("logout").hidden = !user;
  $("user-name").textContent = user?.name ?? "";
  $("login-hint").hidden = Boolean(user);
  $("profile").hidden = !user;
  $("link-account").hidden = Boolean(user?.lichess);
  $("disconnect-play").hidden = !user?.can_play;
  $("month").hidden = true;
  $("games").replaceChildren();
  $("games-status").textContent = user && !user.lichess ? "Подключите Lichess, чтобы увидеть партии" : "";
  monthId++;
  showPlayForm();
  if (user?.lichess) loadMonths();
}

async function loadMonths() {
  const id = ++monthId;
  $("games-status").textContent = "Загружаю партии…";
  try {
    const months = await api("/api/months");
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
    const games = await api(`/api/games/${$("month").value}`);
    if (id !== monthId) return;
    $("games").replaceChildren(...games.map(gameButton));
    $("games-status").textContent = games.length >= LICHESS_LIMIT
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
    if (busy()) return;
    document.querySelector(".game.current")?.classList.remove("current");
    button.classList.add("current");
    openGame(game.pgn, game.color);
  };
  return button;
}

function setupGoogle(clientId) {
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

// --- Игра на Lichess --------------------------------------------------------

const DONE = { mate: "мат", resign: "соперник сдался", stalemate: "пат", timeout: "игрок покинул партию",
  draw: "ничья", outoftime: "время вышло", aborted: "партия отменена", noStart: "партия не началась" };

/** Читает поток NDJSON. onEvent получает каждый объект. */
async function readStream(response, onEvent) {
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : `Ошибка ${response.status}`);
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    const lines = buffer.split("\n");
    buffer = lines.pop();
    for (const text of lines) {
      if (!text) continue;
      const event = JSON.parse(text);
      if (event.error) throw new Error(event.error);
      onEvent(event);
    }
  }
}

async function findGame() {
  if (busy()) return;
  const [minutes, increment] = $("time").value.split("+").map(Number);
  const controller = new AbortController();
  search = controller;
  showPlayControls();
  $("play-status").textContent = $("kind").value === "friend" ? "Ждём ответа соперника…" : "Ищем соперника…";
  let game = null;
  try {
    const response = await fetch("/api/play", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: controller.signal,
      body: JSON.stringify({
        kind: $("kind").value, minutes, increment, level: Number($("level").value),
        rated: $("rated").checked, username: $("opponent").value,
        color: $("kind").value === "random" ? "random" : $("color").value,
      }),
    });
    await readStream(response, (event) => { game = event.game ?? game; });
    $("play-status").textContent = game ? "" : "Соперник не нашёлся";
  } catch (error) {
    $("play-status").textContent = controller.signal.aborted ? "Поиск отменён" : error.message;
  }
  search = null;
  showPlayControls();
  if (game) watchGame(game);
}

async function watchGame(id) {
  training = null;
  clearBoard();
  live = { id, color: "white", white: { name: "…" }, black: { name: "…" }, over: false };
  const mine = live;
  $("play-status").textContent = "Подключаюсь к партии…";
  showPlayControls();
  while (live === mine && !mine.over) {
    try {
      await readStream(await fetch(`/api/play/${id}`), (event) => live === mine && onGameEvent(event));
    } catch (error) {
      $("play-status").textContent = `${error.message}. Переподключаюсь…`;
    }
    if (!mine.over) await new Promise((resolve) => setTimeout(resolve, 2000));
  }
}

function onGameEvent(event) {
  if (event.type === "gameFull") {
    const info = (player) => ({
      name: player.aiLevel ? `Компьютер, уровень ${player.aiLevel}` : player.name || "Аноним",
      elo: player.rating,
    });
    live.white = info(event.white);
    live.black = info(event.black);
    live.color = event.black.id && event.black.id === currentUser.lichess.toLowerCase() ? "black" : "white";
    orientation = live.color;
    startFen = event.initialFen === "startpos" ? DEFAULT_POSITION : event.initialFen;
    onGameState(event.state);
  } else if (event.type === "gameState") {
    onGameState(event);
  } else if (event.type === "opponentGone") {
    live.claimAt = event.gone ? Date.now() + (event.claimWinInSeconds ?? 0) * 1000 : null;
    showPlayControls();
  }
}

function onGameState(state) {
  const atEnd = ply >= line.length;
  line = state.moves ? state.moves.split(" ") : [];
  ply = atEnd ? line.length : Math.min(ply, line.length);
  live.sending = false;
  live.clock = { white: state.wtime, black: state.btime, at: Date.now() };
  const [mine, theirs] = live.color === "white" ? ["wdraw", "bdraw"] : ["bdraw", "wdraw"];
  live.drawOffered = Boolean(state[mine]);
  live.drawReceived = Boolean(state[theirs]);
  live.over = !["created", "started"].includes(state.status);
  if (live.over) {
    let text = "Ничья";
    if (["aborted", "noStart"].includes(state.status)) text = "Партия отменена";
    else if (state.winner) text = state.winner === live.color ? "Вы победили" : "Вы проиграли";
    if (state.winner === live.color || state.status !== "resign") {
      const reason = DONE[state.status];
      if (reason && reason !== "ничья" && !text.startsWith("Партия")) text += `: ${reason}`;
    }
    $("play-status").textContent = text;
    if (currentUser?.lichess) loadMonths();
  } else {
    $("play-status").textContent = live.drawReceived ? "Соперник предлагает ничью"
      : live.drawOffered ? "Вы предложили ничью" : "Идёт партия на Lichess";
  }
  showPlayControls();
  render();
}

async function sendMove(uci) {
  const mine = live;
  const before = line;
  line = [...line, uci];
  ply = line.length;
  mine.sending = true;
  render();
  try {
    await api(`/api/play/${mine.id}/move/${uci}`, { method: "POST" });
  } catch (error) {
    if (live !== mine) return;
    mine.sending = false;
    if (line.length === before.length + 1 && line.at(-1) === uci) line = before;
    ply = line.length;
    render();
    $("play-status").textContent = error.message;
  }
}

async function gameAction(action) {
  try {
    await api(`/api/play/${live.id}/${action}`, { method: "POST" });
  } catch (error) {
    $("play-status").textContent = error.message;
  }
}

function resetResign() {
  delete $("resign").dataset.sure;
  $("resign").textContent = "Сдаться";
}

function showPlayControls() {
  const playing = Boolean(live && !live.over);
  $("play-form").hidden = playing || Boolean(search);
  $("play-controls").hidden = !playing && !search;
  $("cancel-search").hidden = !search;
  $("accept-draw").hidden = $("decline-draw").hidden = !playing || !live.drawReceived;
  $("offer-draw").hidden = !playing || line.length < 2 || live.drawOffered || live.drawReceived;
  $("claim-victory").hidden = !playing || !live.claimAt || Date.now() < live.claimAt;
  $("abort").hidden = !playing || line.length >= 2;
  $("resign").hidden = !playing || line.length < 2;
  clearTimeout(showPlayControls.timer);
  if (playing && live.claimAt > Date.now()) {
    showPlayControls.timer = setTimeout(showPlayControls, live.claimAt - Date.now() + 100);
  }
}

function showPlayForm() {
  const kind = $("kind").value;
  for (const node of document.querySelectorAll("#play-form [data-for]")) {
    node.hidden = !node.dataset.for.split(" ").includes(kind);
  }
  $("opponent").required = kind === "friend";
  // Со случайным соперником Lichess разрешает только рапид и классику.
  for (const option of $("time").options) {
    const [minutes, increment] = option.value.split("+").map(Number);
    option.disabled = option.hidden = kind === "random" && minutes * 60 + increment * 40 < 480;
  }
  if ($("time").selectedOptions[0].disabled) $("time").value = "10+0";
  const allowed = kind === "maia" || Boolean(currentUser?.can_play);
  $("start").hidden = !allowed;
  $("allow-play").hidden = allowed;
}

/** Возвращаемся в партию, если страницу закрыли или обновили. */
async function resumeGame() {
  if (!currentUser?.can_play) return;
  const games = await api("/api/play").catch(() => []);
  if (games.length && !live && !search) watchGame(games[0].id);
}

// --- Тренировка с Maia ------------------------------------------------------

function startTraining() {
  if (busy()) return;
  live = null;
  clearBoard();
  const side = $("color").value === "random" ? ["white", "black"][Math.floor(Math.random() * 2)] : $("color").value;
  training = { color: side, elo: Number($("maia-elo").value) };
  orientation = side;
  $("play-status").textContent = "Тренировка с Maia. Ход можно вернуть кнопкой ◀";
  render();
  maiaReply();
}

async function maiaReply() {
  const mine = training;
  const moves = line.slice(0, ply);
  const chess = positionAt(ply);
  if (chess.isGameOver()) {
    const won = chess.isCheckmate() && color(chess) !== mine.color;
    $("play-status").textContent = chess.isCheckmate() ? (won ? "Вы победили: мат" : "Maia победила: мат") : "Ничья";
    return;
  }
  if (color(chess) === mine.color) return;
  try {
    const [answer] = await Promise.all([
      api("/move", { method: "POST", body: {
        fen: startFen, moves, elo: mine.elo, opponent_elo: mine.elo, top: 20 } }),
      new Promise((resolve) => setTimeout(resolve, 500)),
    ]);
    if (training !== mine || line.slice(0, ply).join() !== moves.join()) return;
    play(pickMove(answer.moves));
  } catch (error) {
    if (training === mine) $("play-status").textContent = error.message;
  }
}

/** Случайный ход с учётом вероятностей: люди не всегда играют самый частый ход. */
function pickMove(moves) {
  let rest = Math.random() * moves.reduce((sum, m) => sum + m.probability, 0);
  return (moves.find((m) => (rest -= m.probability) <= 0) ?? moves[0]).uci;
}

function reviewGame() {
  const chess = new Chess(startFen);
  for (const uci of line) chess.move(toMove(uci));
  for (const [side, tag] of [["white", "White"], ["black", "Black"]]) {
    const [name, elo] = playerInfo(side);
    if (name) chess.setHeader(tag, name);
    const rating = elo ?? training?.elo;
    if (rating) chess.setHeader(`${tag}Elo`, String(rating));
  }
  openGame(chess.pgn(), orientation);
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
$("show-hints").onchange = render;
$("review").onclick = reviewGame;
for (let elo = 800; elo <= 2600; elo += 200) $("maia-elo").append(new Option(elo, elo));
$("maia-elo").value = "1400";
for (let level = 1; level <= 8; level++) $("level").append(new Option(level, level));
for (const time of ["3+2", "5+0", "5+3", "10+0", "10+5", "15+10", "30+0", "30+20"]) {
  $("time").append(new Option(time, time));
}
$("time").value = "10+0";
$("kind").onchange = showPlayForm;
$("play-form").onsubmit = (event) => {
  event.preventDefault();
  if ($("kind").value === "maia") startTraining();
  else findGame();
};
$("cancel-search").onclick = () => search?.abort();
$("accept-draw").onclick = $("offer-draw").onclick = () => gameAction("draw");
$("decline-draw").onclick = () => gameAction("decline-draw");
$("claim-victory").onclick = () => gameAction("claim-victory");
$("abort").onclick = () => gameAction("abort");
$("resign").onclick = () => {
  if ($("resign").dataset.sure) return gameAction("resign");
  // Вместо confirm(): он останавливает часы на странице.
  $("resign").dataset.sure = "1";
  $("resign").textContent = "Точно сдаться?";
  setTimeout(resetResign, 3000);
};
$("disconnect-play").onclick = async () => {
  if (busy()) return;
  try {
    await api("/api/play", { method: "DELETE" });
    showUser(await api("/api/me"));
  } catch (error) {
    $("games-status").textContent = error.message;
  }
};
$("pgn-form").onsubmit = (event) => { event.preventDefault(); openGame($("pgn").value); };
$("logout").onclick = async () => {
  if (busy()) return;
  await api("/api/logout", { method: "POST" }).catch(() => {});
  globalThis.google?.accounts.id.disableAutoSelect();
  showUser(null);
};
document.addEventListener("keydown", (event) => {
  if (event.target.closest("input, textarea, select")) return;
  if (event.key === "ArrowLeft") go(ply - 1);
  if (event.key === "ArrowRight") go(ply + 1);
});

async function init() {
  showUser(null);
  render();
  const loginError = LOGIN_ERRORS[new URLSearchParams(location.search).get("login")];
  $("login-error").textContent = loginError ?? "";
  $("login-error").hidden = !loginError;
  if (location.search) history.replaceState(null, "", "/");
  try {
    setupGoogle((await api("/api/config")).google_client_id);
  } catch (error) {
    $("login-hint").textContent = error.message;
  }
  showUser(await api("/api/me").catch(() => null));
  resumeGame();
}
init();
