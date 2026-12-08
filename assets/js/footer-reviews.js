(() => {
  const feed = document.getElementById("footer-reviews-feed");
  if (!feed) return;

  const postTemplate = document.getElementById("footer-review-post");
  const photoTemplate = document.getElementById("footer-review-photo");
  const formatDate = new Intl.DateTimeFormat("ru-RU", { timeZone: "Europe/Moscow" });

  function isPhotoUrl(value) {
    if (typeof value !== "string") return false;
    try {
      const url = new URL(value);
      return url.protocol === "https:" && /^cdn\d+\.telesco\.pe$/.test(url.host)
        && !url.username && !url.password && url.pathname.startsWith("/file/");
    } catch {
      return false;
    }
  }

  function render(posts) {
    if (!Array.isArray(posts) || posts.length !== 6) throw new Error("Invalid reviews feed");
    const fragment = document.createDocumentFragment();
    const seen = new Set();
    for (const post of posts) {
      if (!Number.isSafeInteger(post?.id) || post.id <= 0 || seen.has(post.id)
          || typeof post.date !== "string" || !Number.isFinite(Date.parse(post.date))
          || typeof post.text !== "string" || !Array.isArray(post.photos)) {
        throw new Error("Invalid Telegram review");
      }
      seen.add(post.id);
      const url = `https://t.me/wagichreview/${post.id}`;
      const card = postTemplate.content.firstElementChild.cloneNode(true);
      const author = card.querySelector(".reviews-preview-author");
      if (typeof post.author === "string" && post.author.trim()) author.textContent = post.author;
      else author.remove();
      const time = card.querySelector("time");
      time.dateTime = post.date;
      time.textContent = formatDate.format(new Date(post.date));
      const copy = card.querySelector("p");
      if (post.text) copy.textContent = post.text;
      else copy.remove();
      card.querySelector(".reviews-preview-link").href = url;

      const photos = card.querySelector(".reviews-preview-photos");
      for (const source of post.photos.filter(isPhotoUrl)) {
        const link = photoTemplate.content.firstElementChild.cloneNode(true);
        const image = link.querySelector("img");
        link.href = url;
        image.addEventListener("error", () => {
          link.hidden = true;
          if (!photos.querySelector("a:not([hidden])")) {
            photos.remove();
            card.classList.remove("has-photo");
          }
        }, { once: true });
        image.src = source;
        photos.append(link);
      }
      if (photos.childElementCount) card.classList.add("has-photo");
      else photos.remove();
      fragment.append(card);
    }
    feed.replaceChildren(fragment);
    feed.hidden = false;
  }

  async function load() {
    const abort = new AbortController();
    const timeout = setTimeout(() => abort.abort(), 5000);
    try {
      const response = await fetch(feed.dataset.endpoint, { credentials: "omit", signal: abort.signal });
      if (!response.ok) throw new Error("Reviews feed unavailable");
      render((await response.json()).posts);
      feed.dataset.source = "live";
    } catch {
      const backup = document.getElementById("footer-reviews-fallback");
      if (backup) render(JSON.parse(backup.textContent));
      feed.dataset.source = "fallback";
    } finally {
      clearTimeout(timeout);
    }
  }

  if (!("IntersectionObserver" in window)) {
    load();
    return;
  }
  const observer = new IntersectionObserver(([entry]) => {
    if (!entry.isIntersecting) return;
    observer.disconnect();
    load();
  }, { rootMargin: "300px" });
  observer.observe(feed.closest("section"));
})();
