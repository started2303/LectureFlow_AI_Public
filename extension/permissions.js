export const detectorFiles=['detector.js','adapters.js','content.js'];

export async function detectTab(tab) {
  const scan = async () => {
    if (!globalThis.LFDetector || !globalThis.LFAdapters) return null;
    const page = globalThis.LFDetector.scan();
    return page.url ? globalThis.LFAdapters.detect(page) : null;
  };
  const detect = async target => {
    await chrome.scripting.executeScript({target, files: detectorFiles});
    return chrome.scripting.executeScript({target, func: scan});
  };
  let results;
  try {
    results = await detect({tabId: tab.id, allFrames: true});
  } catch {
    results = await detect({tabId: tab.id, frameIds: [0]});
  }
  return results.filter(r=>r.result).map(r=>({...r.result,frameId:r.frameId}));
}
