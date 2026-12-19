// Shared entry points for sign-in, demo sessions and the workspace logo.
const homePage = document.getElementById('landing-page');

function isDemoUser() {
    return Boolean(AUTH_TOKEN && AUTH_EMAIL?.endsWith('@demo.lumio'));
}

function startFromDemo(mode = 'register', plan, term) {
    // Signing out discards the demo workspace. Only the chosen tier and
    // period travel with the sign-in prompt across this tab's reload.
    if (isDemoUser()) logout(plan && plan !== 'free' ? [mode, plan, term].join(':') : mode);
}

function openSelectedPlan(plan, term) {
    if (plan !== 'pro' && plan !== 'team') return;
    billingTerm = term === 'yearly' ? 'yearly' : 'monthly';
    showPage('billing', plan);
}

function enterApp() {
    if (!AUTH_TOKEN) return showAuth();
    homePage.hidden = true;
    if (location.hash) history.replaceState(null, '', location.pathname + location.search);
    document.getElementById('demo-notice').hidden = !isDemoUser();
    setAccountEmail();
    refreshBilling();
    refreshCalUsed();
    renderSales();
    loadOnboarding(true);
    const title = document.getElementById('page-title');
    title.tabIndex = -1;
    title.focus({ preventScroll: true });
}

function backToLanding() {
    toggleNav(false);
    homePage.hidden = false;
    homePage.scrollTo({ top: 0, behavior: 'instant' });
    homePage.querySelector('.home-logo').focus({ preventScroll: true });
    homePage.dispatchEvent(new Event('home:show'));
}

(function initHome() {
    const one = selector => homePage.querySelector(selector);
    const all = selector => homePage.querySelectorAll(selector);
    const menu = one('.home-menu');
    const language = one('.home-lang > button');
    const slider = one('#home-budget');
    let term = 'monthly';
    let demoPending = false;

    function toggleMenu(button, open) {
        button.setAttribute('aria-expanded', String(open));
        if (button === language) one('#home-languages').hidden = !open;
        else one('#home-nav').classList.toggle('is-open', open);
    }
    for (const button of [menu, language]) {
        button.onclick = () => {
            const open = button.getAttribute('aria-expanded') !== 'true';
            toggleMenu(button, open);
            if (open && button === menu) one('#home-nav a').focus();
        };
        button.parentElement.addEventListener('keydown', event => {
            if (event.key === 'Escape' && button.getAttribute('aria-expanded') === 'true') {
                toggleMenu(button, false);
                button.focus();
            }
        });
    }
    for (const event of ['click', 'focusin']) {
        homePage.addEventListener(event, e => {
            if (!language.contains(e.target) && (event === 'click' || !e.target.closest('.home-lang'))) toggleMenu(language, false);
            if (!menu.contains(e.target) && (event === 'click' || !e.target.closest('#home-nav'))) toggleMenu(menu, false);
        });
    }
    one('#home-nav').addEventListener('keydown', event => {
        if (event.key === 'Escape') { toggleMenu(menu, false); menu.focus(); }
    });
    all('[data-lang]').forEach(button => {
        button.onclick = () => {
            if (LANG !== button.dataset.lang) toggleLang();
            language.focus();
        };
    });

    // Selecting a paid tier only navigates to billing. The owner explicitly
    // chooses a plan there before an order can be opened.
    function start(mode, plan) {
        if (demoPending) return;
        if (isDemoUser()) return startFromDemo(mode, plan, term);
        if (!AUTH_TOKEN) return showAuth(mode, () => openSelectedPlan(plan, term));
        enterApp();
        openSelectedPlan(plan, term);
    }
    all('[data-start], [data-choose]').forEach(button => {
        button.onclick = () => start('register', button.dataset.choose);
    });
    one('[data-login]').onclick = () => start('login');

    async function demo() {
        if (demoPending) return;
        if (AUTH_TOKEN) return enterApp();
        demoPending = true;
        renderActions();
        try {
            const res = await fetch(API + '/auth/demo', { method: 'POST' });
            const account = await res.json();
            if (!res.ok || !account.demo || !account.token) {
                toast(typeof account.detail === 'string' ? account.detail : T('toast.demoFail'), 'err');
                return;
            }
            if (sessionChanged()) return reloadWorkspace();
            AUTH_TOKEN = account.token;
            AUTH_EMAIL = account.email;
            localStorage.setItem('kol_token', AUTH_TOKEN);
            localStorage.setItem('kol_email', AUTH_EMAIL);
            enterApp();
            const selected = APP_CONFIG.preview?.[slider.value];
            if (selected) {
                budgetSlider.value = selected.budget;
                budgetSlider.dispatchEvent(new Event('input'));
            }
            toast(T('toast.demo'));
            document.getElementById('run-btn').click();
        } catch {
            toast(T('toast.demoFail'), 'err');
        } finally {
            demoPending = false;
            renderActions();
        }
    }
    all('[data-demo]').forEach(button => { button.onclick = demo; });

    function renderActions() {
        const signedIn = AUTH_TOKEN && !isDemoUser();
        one('[data-login]').hidden = Boolean(signedIn);
        all('[data-start], [data-login], [data-choose], [data-demo]').forEach(b => {
            b.disabled = demoPending;
        });
        all('[data-start] span').forEach(s => { s.textContent = T(signedIn ? 'cta.open' : s.dataset.i18n); });
        all('[data-demo]').forEach(b => {
            b.hidden = Boolean(signedIn && b.closest('.home-pitch'));
            const label = b.querySelector('span');
            label.textContent = T(demoPending ? 'cta.wait' : signedIn ? 'cta.open' : isDemoUser() ? 'cta.resume' : label.dataset.i18n);
        });
        const free = one('[data-choose="free"]');
        free.textContent = T(signedIn ? 'cta.open' : free.dataset.i18n);
    }

    function renderExample() {
        const rows = APP_CONFIG.preview;
        const sample = rows?.[slider.value];
        const status = one('#sample-status');
        status.hidden = Boolean(sample);
        one('#home-sample').hidden = !sample;
        if (!sample) {
            if (rows || APP_CONFIG.unavailable) status.textContent = T('how.failed');
            return;
        }
        slider.setAttribute('aria-valuetext', fmt(sample.budget));
        slider.style.setProperty('--progress', slider.value / slider.max * 100 + '%');
        one('#sample-budget').textContent = fmt(sample.budget);
        one('#sample-cost').textContent = fmt(sample.cost);
        one('#sample-gmv').textContent = fmt(sample.gmv);
        one('#sample-roi').textContent = sample.roi.toFixed(2) + '×';
        one('#sample-count').textContent = sample.count;
    }
    slider.oninput = renderExample;

    function renderPricing() {
        const { plans, ai_enabled } = APP_CONFIG;
        one('.home-switch').hidden = !plans;
        all('[data-runs], [data-seats]').forEach(item => item.parentElement.hidden = !plans);
        if (!plans) {
            if (APP_CONFIG.unavailable) one('.price-note').textContent = T('price.failed');
            return;
        }
        all('[data-term]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.term === term)));
        all('[data-plan-id]').forEach(el => {
            const p = plans[el.dataset.planId];
            el.querySelector('[data-price]').textContent = 'RM' + p[term];
            el.querySelector('[data-period]').textContent = T(term === 'yearly' ? 'per.year' : 'per.month');
            el.querySelector('[data-runs]').textContent = p.runs == null ? T('price.unlimited') : T('price.runs', {n:p.runs});
            el.querySelector('[data-seats]').textContent = p.seats === 1 ? T('price.solo') : T('price.seats', {n:p.seats});
            const chats = el.querySelector('[data-chats]');
            const videos = el.querySelector('[data-videos]');
            videos.parentElement.hidden = !APP_CONFIG.video_enabled || !p.videos;
            videos.textContent = p.videos === 1 ? T('price.clip') : T('price.video', {n:p.videos});
            chats.parentElement.hidden = !ai_enabled;
            chats.textContent = p.chats == null ? T('price.noLimit') : T('price.chats', {n:p.chats});
        });
    }
    all('[data-term]').forEach(b => { b.onclick = () => { term = b.dataset.term; renderPricing(); }; });
    function localize() {
        one('#home-language').textContent = LANG === 'zh' ? '中文' : 'EN';
        all('[data-lang]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.lang === LANG)));
        renderActions();
        renderPricing();
        renderExample();
    }
    function loadConfig() {
        // Keep a direct link to a lower section aligned when the example loads.
        const target = document.getElementById(location.hash.slice(1));
        const align = target && homePage.contains(target) &&
            Math.abs(target.getBoundingClientRect().top - one('.home-bar').offsetHeight) < 4;
        const rows = APP_CONFIG.preview;
        if (rows?.length) {
            slider.max = rows.length - 1;
            const initial = Math.max(0, rows.findIndex(row => row.budget === 5000));
            slider.value = initial;
            one('#hero-gmv').textContent = fmt(rows[initial].gmv);
            one('#hero-roi').textContent = rows[initial].roi.toFixed(1) + '×';
            one('.sample-stops').replaceChildren(...rows.map((row, i) => {
                const b = document.createElement('button');
                b.type = 'button';
                b.textContent = fmt(row.budget);
                b.onclick = () => { slider.value = i; renderExample(); };
                return b;
            }));
        }
        localize();
        if (align) target.scrollIntoView({behavior: 'instant'});
    }
    homePage.addEventListener('home:show', renderActions);
    document.addEventListener('lumio:language', localize);
    document.addEventListener('lumio:config', loadConfig);
    loadConfig();
})();
