(async () => {
  const el = id => document.getElementById(id);
  const views = ['头部左目','头部右目','左腕','右腕'].map(name => {
    const box = document.createElement('figure'), image = new Image(), label = document.createElement('figcaption');
    image.alt = name;
    box.append(image, label);
    el('views').append(box);
    return {image, name, label};
  });
  const {token} = await (await fetch('/api/session')).json();
  let notice = '';
  for (const action of ['align','enable','stop']) el(action).onclick = async () => {
    try {
      const response = await fetch('/api/controller', {method:'POST',headers:{'X-Control-Token':token},body:JSON.stringify({action})});
      notice = (await response.json()).error || '';
    } catch { notice = '请求未确认，请检查工作站和机器人状态'; }
  };
  async function refresh() {
    try {
      const s = await (await fetch('/api/controller',{signal:AbortSignal.timeout(1000)})).json();
      el('mode').textContent = {simulate:'模拟设备 · 仅测试数据',preview:'真机 · 只读预览',hardware:'真机 · 输出已配置'}[s.mode];
      el('state').textContent = s.state==='active'?'正在跟随':s.aligned?'已对齐':s.ready?'预览就绪':'等待设备';
      el('align').disabled = !s.ready || s.state==='active';
      el('enable').disabled = !s.ready || !s.aligned || s.state==='active' || s.mode==='preview';
      el('inputs').textContent = (s.inputs||[]).map((v,i)=>`${i?'右':'左'} · 扳机 ${v.trigger.toFixed(2)} / 握把 ${v.squeeze.toFixed(2)}`).join('　');
      el('error').textContent = notice || s.error;
      views.forEach(({image,name,label},i) => {
        const age = s.camera_ms[i], fresh = age!==null && age<=100;
        label.textContent = name + ' · ' + (fresh ? age+' ms':'无新画面');
        image.style.opacity = fresh ? 1 : .25;
        if (fresh && image.complete) image.src = `/api/view/${i}?t=${Date.now()}`;
      });
    } catch {
      el('align').disabled = el('enable').disabled = true;
      el('state').textContent = '工作站连接中断';
      views.forEach(v=>v.image.style.opacity=.25);
    }
    setTimeout(refresh,160);
  }
  refresh();
})();
