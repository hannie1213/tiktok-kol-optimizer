// Service secrets remain write-only. Replacing a configuration requires fresh credentials.
const servicePanel = (() => {
    const definitions = {
        payment: ['TNG 收款人名称','输入 TNG 钱包显示的真实姓名或企业名称。修改名称不会改变资金去向，扫码收款还需要上传收款码。',
            {payee:'收款人名称'}],
        email: ['邮件服务','在 Resend 验证发件域名，创建发信密钥。保存后将接管注册验证、密码重置和订单通知。',
            {from_email:'发件邮箱',operator_email:'接收付款通知的邮箱',base_url:'网站根网址（HTTPS）',api_key:'Resend API Key'},
            'https://resend.com/api-keys','打开 Resend'],
        copilot: ['AI 助手','在 DeepSeek 开放平台创建密钥并确认余额。用于助手对话、脚本和邀约文案，实际使用按服务商标准计费。',
            {api_key:'DeepSeek API Key'},'https://platform.deepseek.com/api_keys','打开 DeepSeek'],
        ai_video: ['AI 视频','在 Replicate 创建令牌并开通计费。生成视频会产生费用，建议在 Render 配置 S3 对象存储以保留成片。',
            {api_key:'Replicate API Token'},'https://replicate.com/account/api-tokens','打开 Replicate'],
        telegram: ['Telegram 提醒','通过 BotFather 创建机器人，向机器人发送 /start 并填写接收通知的聊天 ID。付款通知会包含商家邮箱和订单金额，请使用受信任的会话。',
            {bot_token:'机器人令牌',chat_id:'聊天 ID'},'https://t.me/BotFather','打开 BotFather']
    };
    const dialog = byId('service-dialog');
    const form = byId('service-form');
    let settings = {}, current, sequence = 0, busy = false;
    const notice = byId('service-note');
    function renderBudget({budget, policy} = {}) {
        const panel = byId('video-budget');
        panel.hidden = !budget || !policy;
        if (panel.hidden) return;
        const usd = amount => 'US$' + Number(amount).toLocaleString('en-US', {
            minimumFractionDigits:2, maximumFractionDigits:4
        });
        const paused = budget.available_points < 1;
        const percent = budget.limit_usd > 0 ? Math.min(100, 100 * budget.reserved_usd / budget.limit_usd) : 0;
        panel.innerHTML = `
            <header class="panel-head">
                <h2 id="video-budget-title">AI 视频 · 全站预算 <span class="note">${esc(budget.month)} UTC</span></h2>
                <span class="chip ${paused?'bad':'mute'}">${paused?'预算不足，暂停生成':'预算还可支持 '+esc(budget.available_points)+' 点'}</span>
            </header>
            <div class="video-budget-grid">
                <div>
                    <div class="video-costs"><span>已预留（估算）<b>${usd(budget.reserved_usd)}</b></span>
                        <span>月上限 <b>${usd(budget.limit_usd)}</b></span></div>
                    <progress aria-label="全站视频月预算预留比例" value="${percent}" max="100"></progress>
                    <p class="note">每 5 秒按 ${usd(budget.unit_usd)} 估算，失败也计入预留额。实际费用以供应商账单为准。</p>
                    ${budget.available_points < policy.pack_points ? '<p class="note">剩余预算不足一包，已暂停新加购。</p>' : ''}
                </div>
                <div>
                    <p>每月额度 <b>Pro ${esc(policy.pro)} 点</b> · <b>Team ${esc(policy.team)} 点</b></p>
                    <p>生成 5 秒用 1 点，10 秒用 2 点。加购 ${esc(policy.pack_points)} 点 RM${Number(policy.pack_myr).toFixed(2)}。</p>
                    <p class="note">仅付费会员可用，免费、试用和演示账号无额度。</p>
                </div>
            </div>`;
    }
    async function load(st) {
        renderBudget(st.ai_video);
        const version = ++sequence;
        try {
            const data = await req('/admin/services');
            if (!KEY || version !== sequence) return;
            settings = data.services;
            notice.textContent = data.writable ? '保存后立即生效。测试通过只表示最近一次连接成功。' :
                '请在 Render 设置至少 32 个随机字符的 SERVICE_CONFIG_SECRET，或使用正式 JWT_SECRET 后重新部署。';
            byId('payee-control').innerHTML = `<button data-edit="payment" class="btn" ${data.writable?'':'disabled'}>设置收款人</button>`;
            byId('service-grid').innerHTML = ['email','copilot','ai_video','telegram'].map(id => {
                const item = settings[id];
                const saved = item.source === 'dashboard';
                const label = {none:'未配置',locked:'无法解密',environment:'环境变量',dashboard:item.verified_at?'测试通过':'已保存，待测试'}[item.source];
                const desc = {
                    email:st.email.enabled ? `发件人 ${st.email.from} · 通知邮箱${st.email.operator_email_set?'已设置':'未设置'}` : '发送注册验证、密码重置和付款通知。',
                    copilot:`模型 ${st.copilot.model} · 投放问答与脚本生成`,
                    ai_video:`${st.ai_video.model || 'Replicate'} · ${st.ai_video.storage?'成片存储在对象存储':'未配对象存储，重新部署可能丢失成片'}`,
                    telegram:'商家提交付款凭证时通知管理员。'
                }[id];
                return `<article class="card panel">
                    <header class="panel-head"><h2>${definitions[id][0]}</h2><span class="chip ${item.configured?'ok':'mute'}">${label}</span></header>
                    <p class="note">${esc(desc)}</p>
                    ${item.verified_at ? `<p class="note">最近验证 ${fmtDate(item.verified_at)}</p>`:''}
                    <div class="form-row"><button class="btn" data-edit="${id}" ${data.writable?'':'disabled'}>${saved?'更改配置':'配置服务'}</button>
                    ${saved ? `<button class="btn" data-test="${id}">${['telegram','email'].includes(id)?'发送测试':'测试连接'}</button>`:''}</div>
                </article>`;
            }).join('');
        } catch {
            if (version===sequence) notice.textContent = '读取配置失败，请刷新重试。';
        }
    }
    function edit(id) {
        const [name,desc,fields,url,link] = definitions[id];
        const info = settings[id];
        current = id;
        byId('service-title').textContent = name;
        byId('service-steps').innerHTML = desc + (url ? ` <a href="${url}" target="_blank" rel="noopener noreferrer">${link} ↗</a>`:'');
        byId('service-fields').innerHTML = Object.entries(fields).map(([key,label]) => {
            const secret = ['api_key','bot_token','chat_id'].includes(key);
            const type = secret?'password':key.endsWith('_email')?'email':key==='base_url'?'url':'text';
            const value = info.fields[key] || (key==='base_url'?location.origin:'');
            return `<label>${label}<input name="${key}" type="${type}" value="${esc(value)}" required maxlength="512" autocomplete="${secret?'new-password':'off'}"></label>`;
        }).join('');
        byId('service-tip').textContent = info.source === 'locked' ? '无法解密旧配置。可恢复原服务端密钥，或重新填写并覆盖。' :
            (id==='payment'?'':'密钥加密保存且无法回显，更改配置时请重新输入。') +
            (id==='email'?' 如使用自定义域名，请先在 Render 设置 APP_BASE_URL。':'');
        byId('service-error').textContent = '';
        byId('service-remove').hidden = !['dashboard','locked'].includes(info.source);
        dialog.showModal();
    }
    async function change(id, method, body) {
        if (busy) return;
        busy = true;
        const url = '/admin/services/'+id+(method==='POST'?'/test':'');
        form.querySelectorAll('button').forEach(el=>el.disabled=true);
        try {
            const result = await req(url,{method,body});
            if (!KEY) return;
            dialog.close();
            toast(result.message);
            await loadAll(true);
        } catch (e) {
            if (e.message==='AUTH') logout();
            else if (dialog.open) byId('service-error').textContent = e.message;
            else {
                toast(e.message,'err');
                if (method==='POST') await loadAll(true);
            }
        } finally {
            busy = false;
            form.querySelectorAll('button').forEach(el=>el.disabled=false);
        }
    }
    byId('system').addEventListener('click', event => {
        if (busy) return;
        const {edit:id,test} = event.target.dataset;
        if (id) edit(id);
        if (test) {
            if (['telegram','email'].includes(test) && !confirm('向已配置的'+(test==='email'?'通知邮箱':'Telegram 会话')+'发送一条测试消息？')) return;
            event.target.disabled = true;
            event.target.textContent = '测试中…';
            change(test,'POST').finally(()=> {
                event.target.disabled = false;
                event.target.textContent = '重新测试';
            });
        }
    });
    form.onsubmit = e => {
        e.preventDefault();
        change(current,'PUT',JSON.stringify(Object.fromEntries(new FormData(form))));
    };
    byId('service-remove').onclick = () => {
        if (confirm('移除后台配置后将回退到环境变量。若环境变量未设置，该配置将停用。继续？')) change(current,'DELETE');
    };
    dialog.querySelectorAll('[data-cancel-service]').forEach(btn=>btn.onclick=()=>dialog.close());
    dialog.onclose = () => byId('service-fields').replaceChildren();
    return {load, get busy(){return busy;}, reset(){
        sequence++;
        dialog.close();
        settings = {};
        byId('video-budget').hidden = true;
        byId('video-budget').replaceChildren();
        for (const id of ['service-fields','service-grid','payee-info','payee-control']) byId(id).replaceChildren();
    }};
})();
