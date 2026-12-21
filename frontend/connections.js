// Per-workspace imports. Provider credentials never enter this dialog.
window.lumioSources = (() => {
    const $ = id => document.getElementById(id);
    const modal = $('api-connect-modal');
    const tr = (zh, en) => LANG === 'zh' ? zh : en;
    const root = '/api/connections';
    const sources = {
        tiktok_creator: ['movie','达人广场','Creator marketplace',
            '按账号新增达人或更新粉丝、互动率和受众画像。保留已谈好的报价。',
            'Import creator profiles and refresh audience metrics without changing negotiated fees.'],
        tiktok_shop: ['storefront','店铺结算','Shop results',
            '为已保存的投放导入实际成交额、佣金和订单数，校准后续预测。',
            'Reconcile GMV, commissions and orders for saved campaigns to calibrate forecasts.'],
        third_party: ['bar_chart_4_bars','分析平台','Analytics',
            '用分析报表更新已有达人数据，保留历史指标，便于追踪表现。',
            'Update existing profiles from analytics reports and keep a history of previous metrics.']
    };
    const title = id => tr(sources[id][1], sources[id][2]);
    let states = {}, version = 0;
    async function request(path, opts) {
        const r = await fetch(API + path, opts);
        const body = await r.json().catch(() => null);
        if (!r.ok || !body) throw Error(body?.detail || tr('请求失败，请稍后重试','Please try again later.'));
        return body;
    }
    async function refresh() {
        if (!AUTH_TOKEN) return;
        try {
            const data = await request(root);
            states = Object.fromEntries(data.connections.map(x => [x.id, x]));
        } catch { states = {}; }
        render();
    }
    function render() {
        $('source-cards').innerHTML = Object.entries(sources).map(([id,s]) => {
            const row = states[id];
            const live = row?.status === 'connected';
            const last = row?.last_sync_at;
            return `<article class="source-card glass-card rounded-xl">
                <header><i class="material-symbols-outlined" aria-hidden="true">${s[0]}</i><b>${title(id)}</b>
                <small>${live ? tr('推送已开通','API active') : tr('报表导入','File import')}</small></header>
                <p>${tr(s[3],s[4])}</p>
                <time>${last ? tr('上次同步 ','Last sync ') + new Date(last).toLocaleString() : tr('尚未同步','No imports yet')}</time>
                <button class="btn btn-outline" data-source="${id}"><i class="material-symbols-outlined" aria-hidden="true">link</i>${tr('导入或连接','Import or connect')}</button>
            </article>`;
        }).join('');
    }
    $('source-cards').onclick = e => {
        const btn = e.target.closest('[data-source]');
        if (btn) openSource(btn.dataset.source);
    };
    modal.onclose = () => { version++; modal.replaceChildren(); };
    function openSource(id, apiTab = false) {
        const current = ++version;
        const shop = id === 'tiktok_shop';
        const base = root + '/' + id;
        const live = states[id]?.status === 'connected';
        const template = () => downloadFile(base + '/template' +
            (shop && $('source-campaign').value ? '?campaign_id=' + $('source-campaign').value : ''), id + '.csv');
        modal.innerHTML = `<header><h2 id="source-title">${title(id)}</h2>
            <button id="source-close" aria-label="${tr('关闭','Close')}"><i class="material-symbols-outlined">close</i></button></header>
            <div class="source-tabs">
            <button id="source-import-tab" aria-pressed="${!apiTab}">${tr('报表导入','Import file')}</button>
            <button id="source-api-tab" aria-pressed="${apiTab}">${tr('API 推送','Push API')}</button></div>
            <div id="source-form"></div>
            <div id="source-result" role="status"></div>
            <div class="source-actions" id="source-controls"></div>
            <details><summary>＋ ${tr('登记平台原生直连需求','Request native integration')}</summary>
            <p>${tr('当前支持文件导入和自有系统推送。官方账号授权直连需要平台审批。','File imports and your own system’s pushes are available. Native account access requires platform approval.')}</p>
            <button id="source-interest" class="btn btn-outline">${tr('用当前账号邮箱登记','Register my account email')}</button></details>`;
        if (!modal.open) modal.showModal();
        const form = $('source-form'), controls = $('source-controls'), result = $('source-result');
        const message = (text, bad=false) => {
            result.classList.toggle('error',bad);
            result.textContent = text;
        };
        $('source-close').onclick = () => modal.close();
        $('source-import-tab').onclick = () => openSource(id);
        $('source-api-tab').onclick = () => openSource(id,true);
        async function run(fn) {
            const buttons = [...modal.querySelectorAll('button:not(#source-close),input,select')].filter(el => !el.disabled);
            buttons.forEach(el => el.disabled = true);
            try { await fn(); }
            catch (e) { message(e.message,true); }
            finally { buttons.forEach(el => el.disabled = false); }
        }
        const post = path => request(root + path, {method:'POST', headers:{'Content-Type':'application/json'},
            body:JSON.stringify({integration_type:id,...(path==='/interest' ? {email:AUTH_EMAIL} : {})})});
        $('source-interest').onclick = e => run(async () => {
            const button = e.target;
            await post('/interest');
            button.textContent = tr('已登记','Registered');
        });
        if (apiTab) {
            form.innerHTML = `<p>${tr('通过自有系统把标准 JSON 推送至本工作区。密钥仅允许向此数据源写入。不要把平台密钥填入此处。','Send standard JSON from your own system. The key only writes to this source. Do not supply a provider key.')}</p>
                <pre>POST ${esc(location.origin + base)}/push\nX-Lumio-Key: &lt;key&gt;\nContent-Type: application/json\n\n${shop ?
                    '{"rows":[{"campaign_id":1,"actual_gmv":450,"currency":"USD"}]}' :
                    id==='third_party' ? '{"rows":[{"handle":"example","followers":2400}]}' :
                    '{"rows":[{"handle":"example","country":"MY","category":"beauty","followers":2400,"engagement_rate":0.04}]}'}</pre>
                <p>${tr('最多 500 行。重置密码或重新生成密钥会使旧密钥失效。','Up to 500 records. Password changes and key rotation revoke the old key.')}</p>`;
            if (!states[id]?.can_manage) {
                message(states[id] ? tr('仅正式工作区所有者可管理密钥。','Only registered workspace owners can manage keys.') :
                    tr('暂时无法获取连接状态，请重新打开页面。','Could not load connection status. Reload this page.'));
                return;
            }
            controls.innerHTML = `${live ? `<button id="source-disconnect" class="btn btn-outline">${tr('撤销密钥','Revoke')}</button>`:''}
                <button id="source-connect" class="btn btn-primary">${live ? tr('重新生成密钥','Rotate key'):tr('生成专属密钥','Create key')}</button>`;
            $('source-connect').onclick = () => run(async () => {
                if (live && !confirm(tr('旧密钥会立即失效，确认重置？','Revoke the existing key and replace it?'))) return;
                const data = await post('/connect');
                states[id] = {...states[id], status:data.status};
                render();
                if (current !== version) return;
                message(tr('密钥仅显示一次，请立即安全保存。','Save this key securely. It is shown only once.'));
                controls.innerHTML = '<input readonly id="source-key" aria-label="Lumio API key">';
                $('source-key').value = data.token;
                $('source-key').select();
            });
            if (live) $('source-disconnect').onclick = () => run(async () => {
                if (!confirm(tr('撤销后该接口将停止接收数据。继续？','Stop receiving pushes for this source?'))) return;
                await request(base,{method:'DELETE'});
                await refresh();
                if (current === version) openSource(id,true);
            });
            return;
        }
        const help = shop ? tr('选择未复盘的投放并下载模板。每位达人一行，金额用美元，无成交填 0。确认后会完成复盘并校准预测。','Select an active campaign. Enter one row per creator in USD, including zero sales. Importing finalizes results and updates calibration.') :
            id==='third_party' ? tr('使用达人账号或 kol_id 匹配已有达人，至少填写一项指标。请替换模板示例。','Use a handle or kol_id to match an existing creator. Replace the template example with at least one metric.') :
            tr('替换模板示例。新增需提供账号、国家、品类、粉丝数和互动率，例如 3.5%。没有报价时将估算成本。','Replace the sample with handle, country, category, followers and engagement (e.g. 3.5%). Missing fees are estimated.');
        form.innerHTML = `<p>${help}</p>${shop?`<label>${tr('投放记录','Campaign')}<select id="source-campaign"></select></label>`:''}
            <label>CSV / XLSX / JSON · ${tr('最多 500 行','Up to 500 rows')}<input id="source-file" type="file" accept=".csv,.xlsx,.json"></label>`;
        controls.innerHTML = `<button id="source-template">${tr('下载模板','Download template')}</button>
            <button id="source-preview" class="btn btn-primary">${tr('预览变更','Preview changes')}</button>`;
        $('source-template').onclick = template;
        const file = $('source-file'), campaign = $('source-campaign'), preview = $('source-preview');
        const reset = () => {
            message('');
            preview.textContent = tr('预览变更','Preview changes');
            preview.id = 'source-preview';
        };
        file.onchange = reset;
        if (shop) {
            campaign.onchange = reset;
            run(async () => {
                const active = (await request('/campaigns')).filter(c => c.status==='active');
                for (const c of active) campaign.add(new Option(`#${c.id} · ${c.name}`, c.id));
                if (!active.length) {
                    message(tr('请先在优化器保存一份投放。','Save a campaign in the optimizer first.'));
                    form.hidden = controls.hidden = true;
                }
            });
        }
        preview.onclick = () => run(async () => {
            if (!file.files.length || (shop && !campaign.value)) return message(tr('请先选择报表和对应投放（如适用）。','Select a file and campaign if applicable.'),true);
            const write = preview.id === 'source-commit';
            const body = new FormData();
            body.append('file',file.files[0]);
            body.append('preview',String(!write));
            if (shop) body.append('campaign_id',campaign.value);
            const data = await request(base+'/import',{method:'POST',body});
            if (write) { refresh(); loadTable(); }
            if (current !== version) return;
            const s = data.summary;
            const text = s ? 'GMV $'+s.actual_total_gmv.toFixed(2) + tr(' · 佣金 ',' · Commission ') +
                (s.commission == null ? '—' : '$'+s.commission.toFixed(2)) + tr(' · 订单 ',' · Orders ') + (s.orders ?? '—') :
                tr('新增 ','New ') + data.created + tr(' · 更新 ',' · Updated ') + data.updated + tr(' · 未变 ',' · Unchanged ') + data.unchanged;
            const labels = {create:tr('新增','Add'),update:tr('更新','Update'),unchanged:tr('未变','Unchanged')};
            message((write ? tr('同步完成','Import complete') + '\n' : '') + text + '\n' +
                data.sample.map(x=>`${labels[x.action]} · ${x.name}`).join('\n'));
            if (write) {
                form.hidden = true;
                controls.innerHTML = `<button class="btn btn-primary">${shop?tr('查看投放','View campaigns'):tr('返回达人库','Back to library')}</button>`;
                controls.firstChild.onclick = () => { modal.close(); if (shop) showPage('campaigns'); };
            } else if (data.created || data.updated) {
                preview.id = 'source-commit';
                preview.textContent = tr('确认导入','Confirm import');
            }
        });
    }
    render();
    if (!$('page-creators').classList.contains('hidden')) refresh();
    document.addEventListener('lumio:language',render);
    return {refresh,render};
})();
