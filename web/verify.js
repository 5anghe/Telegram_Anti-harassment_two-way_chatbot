(() => {
  const telegram = window.Telegram?.WebApp;
  const status = document.getElementById("status");
  const widget = document.getElementById("widget");
  const retry = document.getElementById("retry");
  const close = document.getElementById("close");
  const session = new URLSearchParams(window.location.search).get("session");

  telegram?.ready();
  if (!telegram?.initData) return;

  close.addEventListener("click", () => telegram.close());
  if (!session || !/^[A-Za-z0-9_-]{32}$/.test(session)) {
    status.textContent = "验证链接无效，请回到聊天中重新获取验证按钮。";
    close.hidden = false;
    return;
  }

  let widgetId;
  let submitting = false;
  const loadingMessage = "正在加载验证，请稍候。";

  function offerRetry(message) {
    if (submitting) return;
    status.textContent = message;
    retry.hidden = false;
    close.hidden = false;
  }

  async function submit(token) {
    if (submitting) return;
    submitting = true;
    retry.hidden = true;
    status.textContent = "正在确认验证结果，请稍候。";
    try {
      const response = await fetch("/verify", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ initData: telegram.initData, session, token }),
      });
      const result = await response.json();
      status.textContent = result.message;
      retry.hidden = !result.retry;
      close.hidden = false;
      if (response.ok || !result.retry) widget.hidden = true;
    } catch {
      status.textContent = "暂时无法确认验证结果。请重试，或返回聊天查看消息状态。";
      retry.hidden = false;
      close.hidden = false;
    } finally {
      submitting = false;
    }
  }

  retry.addEventListener("click", () => {
    retry.hidden = true;
    if (widgetId === undefined) {
      window.location.reload();
      return;
    }
    status.textContent = "请完成下方验证。";
    window.turnstile.reset(widgetId);
  });

  status.textContent = loadingMessage;
  const script = document.createElement("script");
  script.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
  script.async = true;
  const loadTimer = window.setTimeout(() => {
    offerRetry("验证组件加载超时，请重试。");
  }, 12000);

  script.onerror = () => {
    window.clearTimeout(loadTimer);
    offerRetry("验证组件加载失败，请重试。");
  };
  script.onload = () => {
    window.clearTimeout(loadTimer);
    try {
      retry.hidden = true;
      status.textContent = "请完成下方验证。";
      widget.hidden = false;
      widgetId = window.turnstile.render(widget, {
        sitekey: document.querySelector("main").dataset.siteKey,
        action: "telegram_verify",
        cData: session,
        size: "flexible",
        theme: "auto",
        retry: "never",
        "refresh-expired": "manual",
        callback: submit,
        "error-callback": () => offerRetry("验证组件暂时不可用，请重试。"),
        "expired-callback": () => offerRetry("验证已过期，请重试。"),
        "timeout-callback": () => offerRetry("验证超时，请重试。"),
      });
    } catch {
      offerRetry("验证组件暂时不可用，请重试。");
    }
  };
  document.head.append(script);
})();
