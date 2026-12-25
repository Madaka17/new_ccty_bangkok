// Framed by BKK StreetSmart's Earthquake page: take on that site's look (the .embed rules at the end of the styles)
// and its light/dark mode, which the site shows by a `dark` class on its own <html>. Same origin, so it can be read.
if(window.self !== window.top){
  const root = document.documentElement;
  root.classList.add('embed');
  const siteDark = () => { try { return window.top.document.documentElement.classList.contains('dark'); } catch(e){ return true; } };
  const syncDark = () => { const dark = siteDark(); root.classList.toggle('dark', dark); root.style.colorScheme = dark ? 'dark' : 'light'; };
  syncDark();
  try { new MutationObserver(syncDark).observe(window.top.document.documentElement, {attributes:true, attributeFilter:['class']}); } catch(e){}
}
