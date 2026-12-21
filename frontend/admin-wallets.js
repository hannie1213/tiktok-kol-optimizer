// QR images are private operator uploads. Keep previews in memory only.
const walletPanel = (() => {
    const form = byId('wallet-form'), dialog = byId('wallet-dialog'), file = byId('wallet-file');
    const preview = byId('wallet-preview'), error = byId('wallet-error');
    const methods = ['tng','alipay'];
    const label = method => method === 'tng' ? 'TNG' : method === 'alipay' ? '支付宝' : '旧版收款码';
    const endpoint = method => '/admin/pay-qr?method=' + method;
    let data = {}, generation = 0, current, busy = false, objectUrl, policy;
    function showRate(el, fx) {
        el.classList.toggle('fx-warning', !fx || fx.stale);
        el.textContent = fx ? '1 MYR = ' + fx.rate + ' CNY\n' + fx.source + ' · ' + fx.date +
            (fx.stale ? '\n汇率更新失败，暂用上次保存的参考汇率。' : '') :
            '暂时无法获取汇率。可先保存收款码，汇率恢复后自动接受支付宝新订单。TNG 不受影响。';
    }
    function packLabel(d) {
        const price = d.prices?.video_pack?.['0'];
        return d.fx && policy && price != null ?
            'AI 视频加购 · ' + policy.pack_points + ' 点/包 · ¥' + Number(price).toFixed(2) : '';
    }
    function showPrices(d) {
        showRate(byId('wallet-rate'),d.fx);
        const totals = byId('wallet-totals');
        const pack = byId('wallet-pack');
        pack.textContent = packLabel(d);
        pack.hidden = !pack.textContent;
        totals.hidden = !d.fx;
        if (!d.fx) return;
        // Use the server quote for each term. Multiplying a rounded monthly amount loses fen.
        for (const row of totals.querySelectorAll('[data-months]')) {
            const months = row.dataset.months;
            row.children[1].textContent = '¥' + d.prices.pro[months].toFixed(2);
            row.children[2].textContent = '¥' + d.prices.team[months].toFixed(2);
        }
    }
    function orderFx(order) {
        const fx = order.fx;
        if (order.payment_method !== 'alipay' || !fx) return '';
        return '<span class="sub order-fx">原价 MYR ' + Number(fx.base_myr).toFixed(2) +
            '<br>下单汇率 ' + esc(fx.rate) + '</span>';
    }
    function clearPreview() {
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        objectUrl = null;
        preview.removeAttribute('src');
        preview.hidden = true;
    }
    async function load(videoPolicy = policy) {
        const seq = ++generation;
        const responses = await Promise.allSettled(methods.map(id => req(endpoint(id))));
        if (!KEY || seq !== generation) return;
        policy = videoPolicy;
        let count = 0, failed = false, waiting = false;
        methods.forEach((id,i) => {
            const d = data[id] = responses[i].value;
            const card = byId('wallet-'+id), chip = card.querySelector('.chip');
            const info = card.querySelector('.wallet-info'), button = card.querySelector('[data-wallet]');
            info.replaceChildren();
            const uploaded = d?.uploaded;
            const paused = uploaded && id==='alipay' && !d.fx;
            if (paused) waiting = true;
            else if (uploaded) count++;
            if (!d) failed = true;
            chip.className = 'chip ' + (paused ? 'warn' : uploaded ? 'ok' : 'mute');
            chip.textContent = !d ? '读取失败' : paused ? '已保存，等待汇率' : uploaded ? '已启用' : '未上传';
            if (id==='alipay') {
                const rate = byId('alipay-rate');
                rate.hidden = !d;
                if (d) showRate(rate,d.fx);
            }
            button.disabled = !d;
            button.textContent = uploaded ? (id==='alipay' ? '查看价格与收款码' : '管理收款码') :
                (id==='alipay' ? '设置支付宝' : '上传收款码');
            const note = document.createElement('p');
            note.className = 'note';
            if (uploaded) {
                const img = new Image();
                img.src = d.data_url;
                img.alt = label(id)+' 收款码';
                info.append(img);
                if (id==='alipay') note.textContent = '收款人 ' + d.recipient + '\n';
                if (id==='alipay' && d.fx) {
                    note.textContent += 'Pro ¥'+d.prices.pro['1'].toFixed(2)+'/月 · Team ¥'+d.prices.team['1'].toFixed(2)+'/月\n';
                    const pack = packLabel(d);
                    if (pack) note.textContent += pack+'\n';
                }
                note.textContent += '收款码更新于 ' + fmtDate(d.updated_at);
            } else note.textContent = !d ? '请刷新后重试。' : id==='tng' ? '上传 TNG 个人或商户收款码，以马币收款。' :
                '上传支付宝收款码，按马币标价自动换算人民币金额。';
            info.append(note);
        });
        byId('qr-state').textContent = failed ? '部分收款信息读取失败' : count ? '已启用 '+count+' / 2' :
            waiting ? '等待汇率 · 商家可联系客服' : '未上传 · 商家可联系客服';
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
        byId('wallet-save').textContent = ali && !d.fx ? '保存收款码' : '保存并启用';
        byId('wallet-delete').hidden = !d.uploaded;
        file.required = !d.uploaded || !ali;
        if (ali) showPrices(d);
        if (d.uploaded) {
            preview.src = d.data_url;
            preview.hidden = false;
            if (ali) form.elements.recipient.value = d.recipient;
        }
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
        const when = id==='alipay' && !data[id].fx ? '汇率恢复后自动用于新订单。' : '保存后用于新订单。';
        if (!confirm(remove ? '移除'+title+'收款码并停用此付款方式？历史订单将保留。' :
            '已核对'+title+'收款码、收款人和币种？'+when)) return;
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
    byId('wallet-delete').onclick = () => save(true);
    dialog.oncancel = e => { if (busy) e.preventDefault(); };
    dialog.onclose = () => { clearPreview(); form.reset(); };
    dialog.querySelectorAll('[data-wallet-close]').forEach(b=>b.onclick=()=>dialog.close());
    document.querySelectorAll('[data-wallet]').forEach(b=>b.onclick=()=>edit(b.dataset.wallet));
    return {load,label,orderFx, get busy(){return busy;}, reset(){
        generation++;
        dialog.close();
        data={};
        policy = null;
        byId('alipay-rate').hidden = true;
        document.querySelectorAll('.wallet-info').forEach(el=>el.replaceChildren());
    }};
})();
