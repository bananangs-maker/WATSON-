/* Apply the saved preference before styles paint. */
(()=>{
  const media=window.matchMedia('(prefers-color-scheme: dark)');
  let preference;
  try{preference=localStorage.getItem('ci-theme')}catch{}
  if(!['light','dark'].includes(preference))preference=null;
  function apply(){
    const dark=preference?preference==='dark':media.matches;
    document.documentElement.dataset.theme=dark?'dark':'light';
    const meta=document.querySelector('meta[name="theme-color"]');
    if(meta)meta.content=dark?'#111418':'#f6f6f4';
    const button=document.querySelector('[data-action="theme"]');
    if(button){button.textContent=dark?'라이트 모드':'다크 모드';button.setAttribute('aria-pressed',String(dark));button.setAttribute('aria-label',dark?'라이트 모드로 전환':'다크 모드로 전환')}
  }
  window.CITheme={toggle(){preference=document.documentElement.dataset.theme==='dark'?'light':'dark';try{localStorage.setItem('ci-theme',preference)}catch{}apply()}};
  media.addEventListener('change',()=>{if(!preference)apply()});
  document.addEventListener('DOMContentLoaded',apply);
  apply();
})();
