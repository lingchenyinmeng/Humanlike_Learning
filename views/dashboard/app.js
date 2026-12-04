/* 学习面板 */
(function () {
  "use strict";

  var PREFIX = "/page";
  var api = null;
  var state = { kind: "", page: 1, size: 10, total: 0 };

  function $(id) { return document.getElementById(id); }
  function each(list, fn) { Array.prototype.forEach.call(list || [], fn); }
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  async function call(path, params) {
    // 桥接：路径和参数分开传（拼成 ?a=b 会被判成非法 endpoint）
    if (api && api.apiGet) return await api.apiGet(PREFIX + path, params || {});
    var qs = "";
    if (params) {
      var parts = [];
      for (var k in params) {
        if (params[k] === undefined || params[k] === null || params[k] === "") continue;
        parts.push(encodeURIComponent(k) + "=" + encodeURIComponent(params[k]));
      }
      if (parts.length) qs = "?" + parts.join("&");
    }
    var r = await fetch(PREFIX + path + qs);
    var d = await r.json();
    if (d && d.status === "ok") return d.data;
    throw new Error((d && d.message) || "请求失败");
  }

  async function post(path, body) {
    if (!api || !api.apiPost) throw new Error("桥接不支持 POST");
    return await api.apiPost(PREFIX + path, body || {});
  }

  function renderOverview(d) {
    var need = Math.round(Number(d.need || 0) * 100);
    $("needVal").textContent = need + "%";
    $("needBar").style.width = need + "%";
    $("needHint").textContent = "（到 " + Math.round(Number(d.threshold || 0) * 100) + "% 才想去学）";
    var c = d.counts || {};
    var dp = d.depths || {};
    var cards = [
      ["学过的", d.total || 0, ""],
      ["今天学了", d.today || 0, "次"],
      ["累计", d.studies_total || 0, "次"],
      ["初次 / 再学 / 深度", (dp.initial || 0) + " / " + (dp.relearn || 0) + " / " + (dp.deep || 0), ""]
    ];
    $("stats").innerHTML = cards.map(function (x) {
      return '<div class="stat"><div class="k">' + x[0] + '</div><div class="v">' + x[1] +
        (x[2] ? '<small>' + x[2] + '</small>' : '') + '</div></div>';
    }).join("");
    var runs = d.runs || {};
    var runTxt = runs.total
      ? " · 今天跑了 " + runs.total + " 次（成功 " + Math.round((runs.ok_rate || 0) * 100) + "%，均 " + (runs.avg_rounds || 0) + " 轮 / " + Math.round((runs.avg_ms || 0) / 100) / 10 + " 秒）"
      : "";
    $("hint").textContent = (d.enabled ? "上次学习：" + (d.last_text || "还没学过") : "学习已关闭") + runTxt;

    var wants = (d.drives && d.drives.wants) || [];
    var hint = (d.drives && d.drives.hint) || "";
    $("wantsBox").innerHTML = wants.length
      ? wants.map(function (w) {
          return '<div class="wants-row">想弄明白：' + esc(w) + '</div>';
        }).join("") + (hint ? '<div class="muted small">' + esc(hint) + '</div>' : "")
      : '<div class="empty">人格那边还没有驱动力</div>';
  }

  var srcCn = { unknown: "因为不知道", drives: "人格催的", frequency: "反复出现",
                stale: "复习", curiosity: "好奇", pool: "自己挑的", request: "被问住",
                chat: "聊天里学", panel: "面板上手学", self: "自学" };

  function renderList(d) {
    state.total = d.total || 0;
    var items = d.items || [];
    if (!items.length) {
      $("list").innerHTML = '<div class="empty">还没有学过什么</div>';
      $("pager").innerHTML = "";
      return;
    }
    $("list").innerHTML = items.map(function (it) {
      return '<div class="learn-card" data-id="' + it.id + '">' +
        '<div class="learn-top">' +
        '<span class="tag kind-' + esc(it.kind) + '">' + esc(it.kind_cn) + '</span>' +
        '<span class="tag depth-' + esc(it.depth || "initial") + '">' + esc(it.depth_cn || "") + '</span>' +
        (it.topic_source ? '<span class="tag src">' + esc(srcCn[it.topic_source] || it.topic_source) + '</span>' : '') +
        (it.subject ? '<span class="tag">' + esc(it.subject) + '</span>' : '') +
        '<span class="muted">把握 ' + Math.round((it.confidence || 0) * 100) + '% · ' + esc(it.age) + '</span>' +
        '<button class="ghost tiny del" data-id="' + it.id + '">删</button>' +
        '</div>' +
        '<div class="learn-topic">' + esc(it.topic) + '</div>' +
        (it.content ? '<div class="learn-content">' + esc(it.content) + '</div>' : '') +
        (it.opinion ? '<div class="learn-opinion">我的看法：' + esc(it.opinion) + '</div>' : '') +
        (it.next_question ? '<div class="muted small">下一步想弄明白：' + esc(it.next_question) + '</div>' : '') +
        '</div>';
    }).join("");
    each($("list").querySelectorAll(".del"), function (btn) {
      btn.addEventListener("click", async function (e) {
        e.stopPropagation();
        if (btn.dataset.armed !== "1") {
          btn.dataset.armed = "1";
          btn.textContent = "确认？";
          return;
        }
        try {
          await post("/delete", { id: parseInt(btn.dataset.id, 10) });
          loadList();
          loadOverview();
        } catch (err) {
          $("footHint").textContent = "删除失败：" + err.message;
        }
      });
    });
    var pages = Math.max(1, Math.ceil(state.total / state.size));
    var html = "";
    html += '<button class="ghost" data-p="' + Math.max(1, state.page - 1) + '"' +
      (state.page <= 1 ? " disabled" : "") + ">上一页</button>";
    html += '<span class="muted">' + state.page + " / " + pages + "（共 " + state.total + " 条）</span>";
    html += '<button class="ghost" data-p="' + Math.min(pages, state.page + 1) + '"' +
      (state.page >= pages ? " disabled" : "") + ">下一页</button>";
    $("pager").innerHTML = html;
    each($("pager").querySelectorAll("button"), function (b) {
      b.addEventListener("click", function () {
        state.page = parseInt(b.dataset.p, 10) || 1;
        loadList();
      });
    });
  }

  async function loadOverview() {
    try {
      renderOverview(await call("/overview"));
    } catch (e) {
      $("footHint").textContent = "概览失败：" + e.message;
    }
  }

  async function loadList() {
    $("list").innerHTML = '<div class="empty">加载中…</div>';
    try {
      var d = await call("/learnings", {
        limit: state.size, offset: (state.page - 1) * state.size, kind: state.kind
      });
      renderList(d);
      $("footHint").textContent = "共 " + (d.total || 0) + " 条";
    } catch (e) {
      $("list").innerHTML = '<div class="empty">加载失败：' + esc(e.message) + "</div>";
    }
  }

  async function studyNow() {
    var btn = $("studyBtn");
    btn.disabled = true;
    btn.textContent = "学中…";
    $("footHint").textContent = "正在学（可能要十几秒）…";
    try {
      var d = await post("/study");
      $("footHint").textContent = "学了：「" + (d.topic || "") + "」" +
        (d.opinion ? "（" + d.opinion + "）" : "");
      state.page = 1;
      await loadList();
      await loadOverview();
    } catch (e) {
      $("footHint").textContent = "这次没学成：" + e.message;
    } finally {
      btn.disabled = false;
      btn.textContent = "现在学一个";
    }
  }

  (function bind() {
    each(document.querySelectorAll(".chip"), function (chip) {
      chip.addEventListener("click", function () {
        each(document.querySelectorAll(".chip"), function (c) { c.classList.remove("on"); });
        chip.classList.add("on");
        state.kind = chip.dataset.kind;
        state.page = 1;
        loadList();
      });
    });
    $("refreshBtn").addEventListener("click", function () { loadOverview(); loadList(); });
    $("studyBtn").addEventListener("click", studyNow);
    var tries = 0;
    var t = setInterval(function () {
      if (window.AstrBotPluginPage) {
        api = window.AstrBotPluginPage;
        clearInterval(t);
        loadOverview(); loadList();
      } else if (++tries > 40) {
        clearInterval(t);
        loadOverview(); loadList();
      }
    }, 100);
  })();
})();
