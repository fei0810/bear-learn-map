"use strict";
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const all = (s, el = document) => Array.from(el.querySelectorAll(s));

  // ---------- 试读数据（与原 samples.js 一致） ----------
  const topics = [
    "为什么 KV Cache 能加快生成，却更占显存？",
    "如果上下文变长，缓存要占多少显存？",
    "A 和 B 附近，哪边的山坡更陡？",
  ];
  const slugs = ["cache", "memory", "slope"];
  const samples = [
    [
      ["KV Cache（键值缓存）", "自回归解码时，每层保留历史词元的键和值。下一步只为新词元计算 K 和 V，再用当前查询与历史及当前的键和值做注意力计算。"],
      ["复用历史结果", "在因果注意力中，新词元不会改变历史词元已有的键和值。保存它们以后，每步只需计算新词元的 K 和 V。"],
      ["缓存里存了什么", "每层分别保存 K 和 V。对普通等长批次，两份张量的形状都是 [批量，KV 头数，已存词元数，头维度]。"],
      ["仍需读取多少历史", "固定模型结构，比较全前缀重算和使用缓存的单步解码。前者的注意力计算量随长度 n 平方增长，后者只处理一行查询，仍随 n 线性增长。"],
      ["算清显存账单", "等长、全注意力且各层配置相同时，缓存字节数 = 2 × 层数 × KV 头数 × 头维度 × 词元数 × 批量 × 每个元素的字节数。"],
    ],
    [
      ["算清显存账单", "等长、全注意力且各层配置相同时，缓存字节数 = 2 × 层数 × KV 头数 × 头维度 × 词元数 × 批量 × 每个元素的字节数。"],
      ["先看模型与精度", "从模型配置中找层数、KV 头数和头维度，再确认缓存精度。分组查询注意力中，KV 头数可以少于查询头数。"],
      ["实际用量为何不同", "理论值只计算有效的 K 和 V。预分配、分块和内存对齐会影响实际占用，模型权重和临时张量还会额外消耗显存。"],
      ["每个词元占 0.5 MiB", "假设有 32 层、32 个 KV 头，头维度为 128，每个元素占 2 字节。每个词元要存 2 × 32 × 32 × 128 × 2 = 524,288 字节，即 0.5 MiB。"],
      ["长度改变，容量怎么变", "沿用这组假设，单条序列缓存 4,096 个词元时占 2 GiB。增加到 32,768 个时占 16 GiB，131,072 个时占 64 GiB。这里只做容量推算。"],
    ],
    [
      ["等高线与坡度", "图上 A 和 B 标在山坡的两侧。先看相邻等高线的高差，再比较它们在图上的间距，就能判断哪一侧更陡。"],
      ["等高距 100 m", "图的右上角标着等高距 100 m。沿着相邻的等高线读数，标高依次为 100、200、300、400 和 500 米。"],
      ["等高线的疏密", "沿着与等高线近似垂直的方向看，A 附近的线分得比较开，B 附近的线挨得更近。"],
      ["高差与水平距离", "沿测量方向，平均坡角的正切值等于高差除以水平距离。跨过相同的高差，水平距离越短，坡面就越陡。"],
      ["比较的前提", "直接比较图上线距，前提是等高距和水平比例尺相同。图上的红点和线宽会影响量距，用这幅示意图判断相对陡缓更合适。"],
    ],
  ];
  const questions = [
    ["为什么因果注意力能复用历史的键和值？", "为什么加入新词元后，旧词元的键和值可以保持不变？", "KV 缓存为什么保存 K 和 V，却不用保存历史 Q？", "请具体比较全前缀重算和使用缓存时，新生成一个词元需要的注意力计算量。", "请代入一组模型配置，逐步算出不同上下文长度下的缓存用量。"],
    ["KV 缓存的显存公式中，每一项从哪里来？", "用分组查询注意力时，KV 头数和查询头数怎样区分？", "为什么实际测到的显存占用和理论缓存大小不同？", "如果只把 KV 头数从 32 改为 8，每个词元需要多少缓存？", "同一配置下，序列长度和批量同时翻倍，缓存会增加到多少？"],
    ["如何根据等高线判断坡度？", "怎样从这张图上读出相邻等高线的高差？", "如何沿垂直于等高线的方向比较水平距离？", "为什么同样的高差下，水平距离越短，坡就越陡？", "如果两张图的比例尺不同，还能直接比较线距吗？"],
  ];

  let example = 0;
  let node = 0;
  const nodes = all(".node");
  const typeOf = (i) =>
    example === 2
      ? ["读图问题", "原图信息", "原图信息", "补充解释", "补充解释"][i]
      : i === 0 ? (example ? "当前聚焦" : "核心概念") : i < 3 ? "相关概念" : "深入路径";

  function pick(n) {
    node = n;
    nodes.forEach((btn) => btn.setAttribute("aria-pressed", String(+btn.dataset.node === n)));
    const [label, desc] = samples[example][n];
    $("#detail-type").textContent = typeOf(n);
    $("#detail-label").textContent = label;
    $("#detail-desc").textContent = desc;
    $("#ask-text").textContent = questions[example][n];
  }

  function showCase(id) {
    example = id;
    all(".segmented button").forEach((b) => b.setAttribute("aria-pressed", String(+b.dataset.case === id)));
    $("#topic").textContent = "「" + topics[id] + "」";
    nodes.forEach((btn) => {
      const i = +btn.dataset.node;
      if (i === 0) btn.querySelector("span").textContent = samples[id][0][0];
      else btn.textContent = samples[id][i][0];
    });
    $("#core-type").textContent = typeOf(0);
    $("#left-head").textContent = id === 2 ? "原图信息" : "相关概念";
    $("#right-head").textContent = id === 2 ? "补充解释" : "深入路径";
    $("#full-map").href = "maps/" + slugs[id] + ".html";
    $("#original").hidden = id !== 2;
    const ref = $("#ref");
    ref.href = id === 2 ? "maps/contours.png" : "https://huggingface.co/docs/transformers/en/cache_explanation";
    ref.textContent = id === 2 ? "对照原图" : "核对原理";
    pick(0);
  }

  all(".segmented button").forEach((b) => b.addEventListener("click", () => showCase(+b.dataset.case)));
  nodes.forEach((b) => b.addEventListener("click", () => pick(+b.dataset.node)));
  showCase(0);

  // ---------- 复制 ----------
  let toastTimer;
  function toast(text) {
    const el = $("#toast");
    el.textContent = text;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 2200);
  }
  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      let ok = false;
      try { ok = document.execCommand("copy"); } catch { ok = false; }
      ta.remove();
      return ok;
    }
  }
  function flash(btn, label) {
    const target = btn.querySelector("span") || btn;
    const old = target.textContent;
    if (old === label) return;
    target.textContent = label;
    setTimeout(() => (target.textContent = old), 1600);
  }

  $("#copy-ask").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const ok = await copyText(questions[example][node]);
    if (ok) { flash(btn, "已复制"); toast("追问已复制，粘贴到 AI 对话里继续"); }
    else toast("复制失败，请手动选中文字复制");
  });
  all("[data-copy], [data-copy-from]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const text = btn.dataset.copy || $("#" + btn.dataset.copyFrom).textContent;
      const ok = await copyText(text);
      if (ok) { flash(btn, "已复制"); toast("已复制"); }
      else toast("复制失败，请手动选中文字复制");
    })
  );

  // ---------- 安装环境切换 ----------
  const prefixes = ["/bear-learn-map ", "/bear-learn-map ", "$bear-learn-map ", "用 bear-learn-map 讲一讲，"];
  all(".hosts button").forEach((btn) =>
    btn.addEventListener("click", () => {
      all(".hosts button").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
      $("#example").textContent = prefixes[+btn.dataset.host] + topics[0];
    })
  );

  // ---------- 实录切换 ----------
  const films = [
    { slug: "cache", title: "01 · 从问题到知识地图" },
    { slug: "memory", title: "02 · 沿着一个节点追问" },
    { slug: "slope", title: "03 · 读懂一张等高线图" },
  ];
  const film = $("#film");
  const program = all(".program button");
  function selectFilm(i, autoplay) {
    const f = films[i];
    program.forEach((b) => b.setAttribute("aria-pressed", String(+b.dataset.film === i)));
    const sources = all("source", film);
    sources[0].src = "films/" + f.slug + ".webm";
    sources[1].src = "films/" + f.slug + ".mp4?v=1.5";
    film.poster = "assets/poster-" + f.slug + ".jpg";
    film.setAttribute("aria-label", f.title.replace(/^\d+ · /, ""));
    film.load();
    if (autoplay) film.play().catch(() => {});
    $("#film-title").textContent = f.title;
    $("#film-map").href = "maps/" + f.slug + ".html";
  }
  program.forEach((btn) =>
    btn.addEventListener("click", () => selectFilm(+btn.dataset.film, true))
  );

  // 保留 README 和旧版首页的短片直达链接，进入页面时等待用户点播。
  function openLinkedFilm() {
    const i = films.findIndex((f) => location.hash === "#film-" + f.slug);
    if (i < 0) return;
    selectFilm(i, false);
    $("#films").scrollIntoView({ behavior: "instant" });
  }
  window.addEventListener("hashchange", openLinkedFilm);
  openLinkedFilm();

  // ---------- 首屏视频：减少动态时暂停，离开视口时暂停 ----------
  const hero = $("#hero-video");
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
  let heroVisible = !("IntersectionObserver" in window);
  function updateHero() {
    if (reduce.matches || !heroVisible) hero.pause();
    else hero.play().catch(() => {});
  }
  hero.removeAttribute("autoplay");
  reduce.addEventListener?.("change", updateHero);
  if ("IntersectionObserver" in window) {
    new IntersectionObserver(([entry]) => {
      heroVisible = entry.intersectionRatio >= 0.2;
      updateHero();
    }, { threshold: 0.2 }).observe(hero);
  }
  updateHero();
})();
