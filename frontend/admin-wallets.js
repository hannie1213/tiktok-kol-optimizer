// QR images are private operator uploads. Keep previews in memory only.
const walletPanel = (() => {
    const form = byId('wallet-form'), dialog = byId('wallet-dialog'), file = byId('wallet-file');
    const preview = byId('wallet-preview'), error = byId('wallet-error');
    const methods = ['tng','alipay'];
    const label = method => method === 'tng' ? 'TNG' : method === 'alipay' ? '支付宝' : '旧版收款码';
    const endpoint = method => '/admin/pay-qr?method=' + method;
    let data = {}, generation = 0, current, busy = false, objectUrl;
    function clearPreview() {
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        objectUrl = null;
        preview.removeAttribute('src');
        preview.hidden = true;
    }
    async function load() {
        const seq = ++generation;
        const responses = await Promise.allSettled(methods.map(id => req(endpoint(id))));
        if (!KEY || seq !== generation) return;
        let count = 0, failed = false;
        methods.forEach((id,i) => {
            const d = data[id] = responses[i].value;
            const card = byId('wallet-'+id), chip = card.querySelector('.chip');
            const info = card.querySelector('.wallet-info'), button = card.querySelector('[data-wallet]');
            info.replaceChildren();
            const on = d?.uploaded;
            if (on) count++;
            if (!d) failed = true;
            chip.className = 'chip ' + (on ? 'ok' : 'mute');
            chip.textContent = !d ? '读取失败' : on ? '已启用' : '未上传';
            button.disabled = !d;
            button.textContent = on ? (id==='alipay' ? '更换码或调整价格' : '管理收款码') :
                (id==='alipay' ? '设置支付宝' : '上传收款码');
            const note = document.createElement('p');
            note.className = 'note';
            if (on) {
                const img = new Image();
                img.src = d.data_url;
                img.alt = label(id)+' 收款码';
                info.append(img);
                note.textContent = (id==='alipay' ?
                    '收款人 ' + d.recipient + '\nPro ¥'+d.prices.pro['1'].toFixed(2)+'/月 · Team ¥'+d.prices.team['1'].toFixed(2)+'/月\n' : '') +
                    '更新于 ' + fmtDate(d.updated_at);
            } else note.textContent = !d ? '请刷新后重试。' : id==='tng' ? '上传 TNG 个人或商户收款码，以马币收款。' :
                '上传支付宝收款码，并单独设置 Pro、Team 人民币价格。不会自动换汇。';
            info.append(note);
        });
        byId('qr-state').textContent = failed ? '部分收款信息读取失败' : count ? '已启用 '+count+' / 2' : '未上传 · 商家可联系客服';
    }
    function totals() {
        const plans = ['pro','team'].map(k => Number(form.elements[k].value));
        byId('wallet-totals').textContent = '季付按 3 个月计，年付按 10 个月计。' +
            (plans.every(p=>p>0) ? plans.map((p,i) =>
                '\n'+(i?'Team':'Pro')+'  季付 ¥'+(p*3).toFixed(2)+' · 年付 ¥'+(p*10).toFixed(2)).join('') : '');
    }
    function edit(id) {
        if (busy || !data[id]) return;
        current = id;
        const d = data[id], ali = id==='alipay';
        form.reset();
        clearPreview();
        error.textContent = '';
        byId('wallet-title').textContent = label(id)+(ali?' · 人民币收款':' · 马币收款');
        byId('wallet-file-label').textContent = d.uploaded && ali ? '更换收款码（留空保留现有码）' : '选择收款码图片';
        byId('cny-settings').disabled = byId('cny-settings').hidden = !ali;
        byId('wallet-delete').hidden = !d.uploaded;
        file.required = !d.uploaded || !ali;
        if (d.uploaded) {
            preview.src = d.data_url;
            preview.hidden = false;
            if (ali) {
                form.elements.recipient.value = d.recipient;
                for (const k of ['pro','team']) form.elements[k].value=d.prices[k]['1'].toFixed(2);
            }
        }
        totals();
        dialog.showModal();
    }
    file.onchange = () => {
        clearPreview();
        error.textContent = '';
        const f = file.files[0];
        if (f && f.size > 2*1024*1024) {
            file.value = '';
            error.textContent = '文件超过 2 MB，请重新选择。';
            file.required = true;
            return;
        }
        const src = f ? (objectUrl = URL.createObjectURL(f)) : data[current].data_url;
        if (src) { preview.src = src; preview.hidden = false; }
    };
    async function save(remove) {
        if (busy || !KEY) return;
        const id = current, title = label(id);
        if (!remove && (!preview.complete || !preview.naturalWidth)) {
            error.textContent = '无法读取图片，请检查后重新选择。';
            return;
        }
        if (!confirm(remove ? '移除'+title+'收款码并停用此付款方式？历史订单将保留。' :
            '已核对'+title+'收款码、收款人和金额？保存后立即用于新订单。')) return;
        busy = true;
        const buttons = [...form.querySelectorAll('button,input')];
        const body = new FormData(form);
        if (file.files[0]) body.append('file',file.files[0]);
        buttons.forEach(b=>b.disabled=true);
        try {
            const response = await fetch(API+endpoint(id), {method:remove?'DELETE':'POST',
                headers:{'X-Admin-Key':KEY,'X-Lang':'zh'},body:remove?undefined:body});
            if (response.status===403) return logout();
            if (!response.ok) throw Error((await response.json()).detail || '操作失败，请重试');
            if (!KEY) return;
            dialog.close();
            toast(title+(remove?'已停用':'收款设置已更新'));
            await load();
        } catch (e) { error.textContent=e.message; }
        finally { busy=false; buttons.forEach(b=>b.disabled=false); }
    }
    form.onsubmit = event => { event.preventDefault(); save(false); };
    form.oninput = totals;
    byId('wallet-delete').onclick = () => save(true);
    dialog.oncancel = e => { if (busy) e.preventDefault(); };
    dialog.onclose = () => { clearPreview(); form.reset(); };
    dialog.querySelectorAll('[data-wallet-close]').forEach(b=>b.onclick=()=>dialog.close());
    document.querySelectorAll('[data-wallet]').forEach(b=>b.onclick=()=>edit(b.dataset.wallet));
    return {load,label, get busy(){return busy;}, reset(){
        generation++;
        dialog.close();
        data={};
        document.querySelectorAll('.wallet-info').forEach(el=>el.replaceChildren());
    }};
})();
