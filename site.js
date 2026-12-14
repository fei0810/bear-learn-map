"use strict";
const $ = (s) => document.querySelector(s);
const all = (s) => Array.from(document.querySelectorAll(s));
const slugs = ["cache", "memory", "slope"];
const topics = [
  "为什么 KV Cache 能加快生成，却更占显存？",
  "如果上下文变长，缓存要占多少显存？",
  "A 和 B 附近，哪边的山坡更陡？",
];
const questions = [
  [
    "为什么因果注意力能复用历史的键和值？",
    "为什么加入新词元后，旧词元的键和值可以保持不变？",
    "KV 缓存为什么保存 K 和 V，却不用保存历史 Q？",
    "请具体比较全前缀重算和使用缓存时，新生成一个词元需要的注意力计算量。",
    "请代入一组模型配置，逐步算出不同上下文长度下的缓存用量。",
  ],
  [
    "KV 缓存的显存公式中，每一项从哪里来？",
    "用分组查询注意力时，KV 头数和查询头数怎样区分？",
    "为什么实际测到的显存占用和理论缓存大小不同？",
    "如果只把 KV 头数从 32 改为 8，每个词元需要多少缓存？",
    "同一配置下，序列长度和批量同时翻倍，缓存会增加到多少？",
  ],
  [
    "如何根据等高线判断坡度？",
    "怎样从这张图上读出相邻等高线的高差？",
    "如何沿垂直于等高线的方向比较水平距离？",
    "为什么同样的高差下，水平距离越短，坡就越陡？",
    "如果两张图的比例尺不同，还能直接比较线距吗？",
  ],
];
const nodes = all(".tree button");
let example = 0,
  node = 0;
function pick(n) {
  node = n;
  nodes.forEach((btn, i) => btn.setAttribute("aria-pressed", i === n));
  $("#type").textContent =
    example === 2
      ? ["读图问题", "原图信息", "原图信息", "补充解释", "补充解释"][n]
      : n === 0
        ? example
          ? "当前聚焦"
          : "核心概念"
        : n < 3
          ? "相关概念"
          : "深入路径";
  const [name, desc] = samples[example][n];
  $("#label").textContent = name;
  $("#explanation").textContent = desc;
}
function showCase(id) {
  example = id;
  $("#question").textContent = topics[id];
  $(".tree").setAttribute("aria-label", topics[id] + " 选择一个节点");
  nodes.forEach((btn, i) => (btn.textContent = samples[id][i][0]));
  $("#full").href = "maps/" + slugs[id] + ".html";
  $("#ref").href =
    id === 2
      ? "maps/contours.png"
      : "https://huggingface.co/docs/transformers/en/cache_explanation";
  $("#ref").textContent = id === 2 ? "对照原图" : "核对原理";
  $("#original").hidden = id !== 2;
  all(".tabs button").forEach((btn, i) =>
    btn.setAttribute("aria-pressed", i === id),
  );
  pick(0);
}
nodes.forEach((btn, n) => (btn.onclick = () => pick(n)));
all("[data-case]").forEach((btn) =>
  btn.addEventListener("click", () => showCase(+btn.dataset.case)),
);
showCase(0);
$("#original").onclick = () => $("#picture").showModal();
let timer;
function toast(text) {
  $("#msg").textContent = text;
  clearTimeout(timer);
  timer = setTimeout(() => ($("#msg").textContent = ""), 2500);
}
all("[data-copy]").forEach(
  (btn) =>
    (btn.onclick = async () => {
      const value =
        btn.id === "ask"
          ? questions[example][node]
          : btn.parentNode.querySelector("code").textContent;
      try {
        await navigator.clipboard.writeText(value);
      } catch {
        window.prompt("请复制以下内容", value);
        return;
      }
      const use = btn.querySelector("use"),
        href = use.getAttribute("href");
      if (!href.endsWith("#check")) {
        use.setAttribute("href", "assets/icons.svg#check");
        setTimeout(() => use.setAttribute("href", href), 1700);
      }
      toast(btn.id === "ask" ? "追问已复制，请粘贴到 AI 对话中" : "已复制");
    }),
);
all(".hosts button").forEach(
  (btn, i, group) =>
    (btn.onclick = () => {
      group.forEach((el) => el.setAttribute("aria-pressed", btn === el));
      $(".example code").textContent =
        [
          "/bear-learn-map ",
          "/bear-learn-map ",
          "$bear-learn-map ",
          "用 bear-learn-map 讲一讲，",
        ][i] + topics[0];
    }),
);
const player = $("#player"),
  video = $("video"),
  list = all("#program a");
function feature(i) {
  list.forEach((a, k) => a.classList.toggle("active", i === k));
  const name = slugs[i];
  $(".screen").dataset.play = i;
  $(".screen").href = "#film-" + name;
  $("#poster").src = "assets/" + name + ".jpg";
  $("#poster").alt =
    "播放「" +
    list[i].querySelector("div").firstChild.textContent.trim() +
    "」";
}
feature(0);
list.forEach((a, i) =>
  ["pointerenter", "focus"].forEach((e) =>
    a.addEventListener(e, () => feature(i)),
  ),
);
function openFilm(i, autoplay) {
  const name = slugs[i];
  feature(i);
  $("#film-title").textContent = list[i]
    .querySelector("div")
    .firstChild.textContent.trim();
  video.poster = "assets/" + name + ".jpg";
  $("#download").href = video.src = "films/" + name + ".mp4";
  $("#match").href = "maps/" + name + ".html";
  if (!player.open) player.showModal();
  if (autoplay) video.play().catch(() => {});
}
all("[data-play]").forEach(
  (a) =>
    (a.onclick = (e) => {
      e.preventDefault();
      const i = +a.dataset.play;
      history.pushState({ film: true }, "", "#film-" + slugs[i]);
      openFilm(i, true);
    }),
);
all("dialog").forEach((dialog) => {
  dialog.querySelector("button").onclick = () => dialog.close();
  dialog.addEventListener("click", (ev) => {
    if (ev.target === dialog) dialog.close();
  });
});
player.addEventListener("close", () => {
  video.pause();
  video.removeAttribute("src");
  video.load();
  if (location.hash.startsWith("#film-")) {
    if (history.state?.film) history.back();
    else history.replaceState(null, "", "#films");
  }
});
function onHash() {
  const i = slugs.indexOf(location.hash.slice(6));
  if (location.hash.startsWith("#film-") && i >= 0) openFilm(i, false);
  else if (player.open) player.close();
}
addEventListener("hashchange", onHash);
onHash();
