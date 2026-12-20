const $ = (id) => document.getElementById(id);
const state = { user: null, users: [], tasks: [], totalTasks: 0, filter: "all", register: false, editingId: null };
const TASK_PAGE_SIZE = 500;
const statusNames = { todo: "Cần làm", doing: "Đang làm", done: "Hoàn thành" };
const priorityNames = { low: "Thấp", medium: "Trung bình", high: "Cao" };

async function api(path, { meta = false, ...options } = {}) {
  const response = await fetch(`/api${path}`, {
    credentials: "same-origin",
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (response.status === 401 && state.user) {
    // Phiên hết hạn hoặc đã bị thu hồi: quay về màn hình đăng nhập thay vì báo lỗi rời rạc.
    const message = "Phiên đăng nhập đã hết hạn, hãy đăng nhập lại";
    showAuth(message);
    throw new Error(message);
  }
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((x) => x.msg).join("; ") : data.detail;
    throw new Error(detail || `Yêu cầu thất bại (${response.status})`);
  }
  return meta ? { data, headers: response.headers } : data;
}

// Khóa nút trong lúc yêu cầu của chính nó đang chạy, để bấm đúp không tạo dữ liệu trùng.
async function withBusy(button, action) {
  button.disabled = true;
  try { return await action(); }
  finally { button.disabled = false; }
}

async function loadUsers() {
  state.users = await api("/users");
  renderAssignees();
}

async function loadTasks() {
  const { data, headers } = await api(`/tasks?limit=${TASK_PAGE_SIZE}`, { meta: true });
  state.tasks = data;
  state.totalTasks = Number(headers.get("X-Total-Count")) || data.length;
  renderTasks();
}

function showAuth(message = "") {
  state.user = null;
  if ($("edit-dialog").open) $("edit-dialog").close();
  $("auth-error").textContent = typeof message === "string" ? message : "";
  $("auth-view").classList.remove("hidden");
  $("app-view").classList.add("hidden");
  $("logout").classList.add("hidden");
  $("account").classList.add("hidden");
  if ($("account-dialog").open) $("account-dialog").close();
  $("whoami").textContent = "";
}

async function showApp(user) {
  state.user = user;
  $("auth-view").classList.add("hidden");
  $("app-view").classList.remove("hidden");
  $("logout").classList.remove("hidden");
  $("account").classList.remove("hidden");
  $("whoami").textContent = user.name;
  try {
    const [history, health] = await Promise.all([
      api("/chat/history"), api("/health"), loadUsers(), loadTasks(),
    ]);
    renderHistory(history);
    $("ai-banner").textContent = health.ai_mode === "demo"
      ? "Chế độ demo: chatbot trả lời theo quy tắc mẫu, chưa gọi OpenAI."
      : "Trợ lý dùng OpenAI và chỉ nhận những công việc bạn có quyền xem.";
  } catch (error) {
    $("task-error").textContent = error.message;
  }
}

function renderAssignees() {
  const select = $("task-assignee");
  const previous = select.value;  // giữ lựa chọn đang dở khi danh sách được tải lại
  select.replaceChildren();
  for (const user of state.users) {
    const option = document.createElement("option");
    option.value = user.id;
    option.textContent = user.id === state.user.id ? `${user.name} (tôi)` : user.name;
    select.append(option);
  }
  const stillThere = state.users.some((user) => String(user.id) === previous);
  select.value = stillThere ? previous : String(state.user.id);
}

function renderTasks() {
  const list = $("task-list");
  list.replaceChildren();
  const filtered = state.filter === "all" ? state.tasks : state.tasks.filter((task) => task.status === state.filter);
  const open = state.tasks.filter((task) => task.status !== "done").length;
  const high = state.tasks.filter((task) => task.status !== "done" && task.priority === "high").length;
  $("stats").innerHTML = `<div class="stat"><strong>${state.tasks.length}</strong><span>Tổng việc</span></div><div class="stat"><strong>${open}</strong><span>Đang mở</span></div><div class="stat"><strong>${high}</strong><span>Ưu tiên cao</span></div>`;
  if (!filtered.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "Chưa có công việc trong nhóm này.";
    list.append(empty);
    $("task-count").textContent = "";
    return;
  }
  for (const task of filtered) list.append(makeTaskCard(task));
  $("task-count").textContent = state.totalTasks > state.tasks.length
    ? `Đang hiển thị ${state.tasks.length} trên ${state.totalTasks} công việc mới nhất.`
    : "";
}

function makeTaskCard(task) {
  const card = document.createElement("article");
  card.className = "task-card";
  const top = document.createElement("div");
  top.className = "task-top";
  const title = document.createElement("h3");
  title.textContent = task.title;
  const priority = document.createElement("span");
  priority.className = `badge ${task.priority}`;
  priority.textContent = `Ưu tiên ${priorityNames[task.priority]}`;
  top.append(title, priority);
  card.append(top);
  if (task.description) {
    const desc = document.createElement("p");
    desc.textContent = task.description;
    card.append(desc);
  }
  const assignee = state.users.find((user) => user.id === task.assignee_id);
  const meta = document.createElement("div");
  meta.className = "task-meta";
  for (const value of [`#${task.id}`, `Người làm: ${assignee?.name || "Không rõ"}`, `Hạn: ${task.due_date || "Chưa đặt"}`]) {
    const span = document.createElement("span");
    span.textContent = value;
    meta.append(span);
  }
  card.append(meta);
  const actions = document.createElement("div");
  actions.className = "task-actions";
  const status = document.createElement("select");
  status.setAttribute("aria-label", `Trạng thái của ${task.title}`);
  for (const [key, label] of Object.entries(statusNames)) {
    const option = document.createElement("option");
    option.value = key;
    option.textContent = label;
    status.append(option);
  }
  status.value = task.status;
  status.addEventListener("change", async () => {
    try {
      const updated = await api(`/tasks/${task.id}`, { method: "PATCH", body: JSON.stringify({ status: status.value }) });
      state.tasks = state.tasks.map((item) => item.id === updated.id ? updated : item);
      renderTasks();
    } catch (error) {
      status.value = task.status;
      $("task-error").textContent = error.message;
    }
  });
  actions.append(status);
  if (task.created_by_id === state.user.id) {
    const edit = document.createElement("button");
    edit.className = "secondary small";
    edit.textContent = "Sửa";
    edit.addEventListener("click", () => openEdit(task));
    actions.append(edit);
    const remove = document.createElement("button");
    remove.className = "delete-button";
    remove.textContent = "Xóa";
    remove.addEventListener("click", async () => {
      if (!confirm(`Xóa công việc “${task.title}”?`)) return;
      try {
        await api(`/tasks/${task.id}`, { method: "DELETE" });
        state.tasks = state.tasks.filter((item) => item.id !== task.id);
        renderTasks();
      } catch (error) { $("task-error").textContent = error.message; }
    });
    actions.append(remove);
  } else {
    const giveBack = document.createElement("button");
    giveBack.className = "secondary small";
    giveBack.textContent = "Trả lại";
    giveBack.title = "Trả việc này lại cho người giao";
    giveBack.addEventListener("click", async () => {
      if (!confirm(`Trả công việc “${task.title}” lại cho người giao?`)) return;
      await withBusy(giveBack, async () => {
        try {
          await api(`/tasks/${task.id}`, { method: "PATCH", body: JSON.stringify({ assignee_id: task.created_by_id }) });
          state.tasks = state.tasks.filter((item) => item.id !== task.id);
          state.totalTasks = Math.max(0, state.totalTasks - 1);
          renderTasks();
        } catch (error) { $("task-error").textContent = error.message; }
      });
    });
    actions.append(giveBack);
  }
  card.append(actions);
  return card;
}

async function openEdit(task) {
  try { await loadUsers(); } catch { /* dùng danh sách đang có */ }
  state.editingId = task.id;
  $("edit-title").value = task.title;
  $("edit-description").value = task.description;
  $("edit-priority").value = task.priority;
  $("edit-due").value = task.due_date || "";
  const select = $("edit-assignee");
  select.replaceChildren();
  for (const user of state.users) {
    const option = document.createElement("option");
    option.value = user.id;
    option.textContent = user.name;
    select.append(option);
  }
  select.value = String(task.assignee_id);
  $("edit-error").textContent = "";
  $("edit-dialog").showModal();
}

$("close-edit").addEventListener("click", () => $("edit-dialog").close());
$("edit-form").addEventListener("submit", (event) => {
  event.preventDefault();
  $("edit-error").textContent = "";
  withBusy(event.submitter || $("edit-form").querySelector("button[type=submit]"), async () => { try {
    const updated = await api(`/tasks/${state.editingId}`, { method: "PATCH", body: JSON.stringify({
      title: $("edit-title").value.trim(),
      description: $("edit-description").value.trim(),
      priority: $("edit-priority").value,
      assignee_id: Number($("edit-assignee").value),
      due_date: $("edit-due").value || null,
    }) });
    state.tasks = state.tasks.map((item) => item.id === updated.id ? updated : item);
    $("edit-dialog").close();
    renderTasks();
  } catch (error) { $("edit-error").textContent = error.message; } });
});

function addBubble(role, content) {
  const bubble = document.createElement("div");
  bubble.className = `bubble ${role === "user" ? "user" : "assistant"}`;
  bubble.textContent = content;
  $("chat-messages").append(bubble);
  $("chat-messages").scrollTop = $("chat-messages").scrollHeight;
}

function renderHistory(history) {
  $("chat-messages").replaceChildren();
  if (!history.length) addBubble("assistant", "Xin chào! Bạn có thể hỏi tôi về những công việc được giao, tiến độ hoặc việc cần ưu tiên.");
  for (const item of history) addBubble(item.role, item.content);
}

$("login-tab").addEventListener("click", () => setAuthMode(false));
$("register-tab").addEventListener("click", () => setAuthMode(true));
function setAuthMode(register) {
  state.register = register;
  $("login-tab").classList.toggle("active", !register);
  $("register-tab").classList.toggle("active", register);
  $("name-field").classList.toggle("hidden", !register);
  $("name").required = register;
  $("password").minLength = register ? 10 : 1;
  $("password").autocomplete = register ? "new-password" : "current-password";
  $("auth-submit").firstChild.textContent = register ? "Tạo tài khoản " : "Đăng nhập ";
  $("auth-error").textContent = "";
}
$("auth-form").addEventListener("submit", (event) => {
  event.preventDefault();
  $("auth-error").textContent = "";
  const email = $("email").value.trim();
  const password = $("password").value;
  withBusy($("auth-submit"), async () => { try {
    if (state.register) await api("/auth/register", { method: "POST", body: JSON.stringify({ name: $("name").value.trim(), email, password }) });
    const user = await api("/auth/login", { method: "POST", body: JSON.stringify({ email, password }) });
    $("password").value = "";
    await showApp(user);
  } catch (error) { $("auth-error").textContent = error.message; } });
});
$("logout").addEventListener("click", async () => {
  await api("/auth/logout", { method: "POST" }).catch(() => {});
  showAuth();
});
$("task-form").addEventListener("submit", (event) => {
  event.preventDefault();
  $("task-error").textContent = "";
  withBusy($("task-form").querySelector("button[type=submit]"), async () => { try {
    const task = await api("/tasks", { method: "POST", body: JSON.stringify({
      title: $("task-title").value.trim(), description: $("task-description").value.trim(),
      assignee_id: Number($("task-assignee").value), priority: $("task-priority").value,
      due_date: $("task-due").value || null,
    }) });
    state.tasks.unshift(task);
    state.totalTasks += 1;
    $("task-form").reset();
    $("task-assignee").value = String(state.user.id);
    renderTasks();
  } catch (error) { $("task-error").textContent = error.message; } });
});
$("refresh-tasks").addEventListener("click", () => withBusy($("refresh-tasks"), async () => {
  $("task-error").textContent = "";
  try { await Promise.all([loadUsers(), loadTasks()]); }
  catch (error) { $("task-error").textContent = error.message; }
}));
$("clear-chat").addEventListener("click", () => {
  if (!confirm("Xóa toàn bộ lịch sử trò chuyện với trợ lý?")) return;
  withBusy($("clear-chat"), async () => {
    try { await api("/chat/history", { method: "DELETE" }); renderHistory([]); }
    catch (error) { $("chat-error").textContent = error.message; }
  });
});
$("account").addEventListener("click", () => {
  $("password-form").reset();
  $("delete-account-form").reset();
  $("password-message").textContent = "";
  $("delete-message").textContent = "";
  $("account-dialog").showModal();
});
$("close-account").addEventListener("click", () => $("account-dialog").close());
$("password-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const message = $("password-message");
  message.textContent = "";
  withBusy($("password-form").querySelector("button[type=submit]"), async () => {
    try {
      await api("/auth/password", { method: "POST", body: JSON.stringify({
        current_password: $("current-password").value, new_password: $("new-password").value,
      }) });
      $("password-form").reset();
      message.className = "muted-note";
      message.textContent = "Đã đổi mật khẩu. Các phiên đăng nhập khác đã bị đăng xuất.";
    } catch (error) { message.className = "error"; message.textContent = error.message; }
  });
});
$("delete-account-form").addEventListener("submit", (event) => {
  event.preventDefault();
  $("delete-message").textContent = "";
  if (!confirm("Xóa vĩnh viễn tài khoản này? Không thể hoàn tác.")) return;
  withBusy($("delete-account-form").querySelector("button[type=submit]"), async () => {
    try {
      await api("/auth/me", { method: "DELETE", body: JSON.stringify({ password: $("delete-password").value }) });
      showAuth("Tài khoản đã được xóa.");
    } catch (error) { $("delete-message").textContent = error.message; }
  });
});
document.querySelectorAll(".filter").forEach((button) => button.addEventListener("click", () => {
  state.filter = button.dataset.filter;
  document.querySelectorAll(".filter").forEach((item) => item.classList.toggle("active", item === button));
  renderTasks();
}));
$("chat-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("chat-error").textContent = "";
  const message = $("chat-input").value.trim();
  if (!message) return;
  const button = $("chat-form").querySelector("button");
  button.disabled = true;
  try {
    const { reply } = await api("/chat", { method: "POST", body: JSON.stringify({ message }) });
    addBubble("user", message);
    addBubble("assistant", reply);
    $("chat-input").value = "";
  } catch (error) { $("chat-error").textContent = error.message; }
  finally { button.disabled = false; }
});

api("/auth/me").then(showApp).catch(showAuth);
