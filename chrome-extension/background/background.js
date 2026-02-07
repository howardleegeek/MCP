// Background Service Worker

console.log('🦞 Twitter Poster background service worker started');

// Initialize extension
chrome.runtime.onInstalled.addListener((details) => {
  if (details.reason === 'install') {
    console.log('Twitter Poster extension installed');
    
    // Set default config
    chrome.storage.local.set({
      twitterPosterConfig: {
        rapidapiHost: 'twitter-api45.p.rapidapi.com'
      },
      twitterPosterStats: {
        today: 0,
        total: 0,
        lastPost: null,
        lastDate: new Date().toDateString()
      }
    });
  }
});

// Handle messages
chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
  if (request.action === 'openPopup') {
    chrome.action.openPopup();
  }
  
  if (request.action === 'getConfig') {
    chrome.storage.local.get('twitterPosterConfig').then(sendResponse);
    return true;
  }
  
  if (request.action === 'updateStats') {
    updateStats().then(sendResponse);
    return true;
  }
});

// Context menu
chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({
    id: 'tweetSelection',
    title: '🦞 发推选中内容',
    contexts: ['selection']
  });
  
  chrome.contextMenus.create({
    id: 'tweetLink',
    title: '🦞 发推当前链接',
    contexts: ['page']
  });
});

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId === 'tweetSelection') {
    const text = info.selectionText;
    if (text.length > 280) {
      chrome.notifications.create({
        type: 'basic',
        iconUrl: 'icons/icon48.png',
        title: '内容过长',
        message: '选中的内容超过 280 字符'
      });
      return;
    }
    
    // Store text and open popup
    chrome.storage.local.set({ tempTweetText: text }).then(() => {
      chrome.action.openPopup();
    });
  }
  
  if (info.menuItemId === 'tweetLink') {
    const text = `Check out: ${info.pageUrl}`;
    chrome.storage.local.set({ tempTweetText: text }).then(() => {
      chrome.action.openPopup();
    });
  }
});

// Alarm for scheduled posts
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name.startsWith('scheduled-post-')) {
    // Handle scheduled post
    console.log('Scheduled post triggered:', alarm.name);
  }
});

// Helper functions
async function updateStats() {
  const { twitterPosterStats } = await chrome.storage.local.get('twitterPosterStats');
  const stats = twitterPosterStats || { today: 0, total: 0, lastPost: null, lastDate: new Date().toDateString() };
  
  const today = new Date().toDateString();
  if (stats.lastDate !== today) {
    stats.today = 0;
    stats.lastDate = today;
  }
  
  stats.today++;
  stats.total++;
  stats.lastPost = new Date().toISOString();
  
  await chrome.storage.local.set({ twitterPosterStats: stats });
  return stats;
}

// Badge update
async function updateBadge() {
  const { twitterPosterStats } = await chrome.storage.local.get('twitterPosterStats');
  const stats = twitterPosterStats || { today: 0 };
  
  chrome.action.setBadgeText({
    text: stats.today > 0 ? String(stats.today) : ''
  });
  
  chrome.action.setBadgeBackgroundColor({
    color: '#FF4500'
  });
}

// Update badge every minute
setInterval(updateBadge, 60000);
updateBadge();
