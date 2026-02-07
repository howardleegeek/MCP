// Content Script - Runs on Twitter pages

console.log('🦞 Twitter Poster extension loaded');

// Listen for messages from popup
chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
  if (request.action === 'postTweet') {
    postTweet(request.text).then(sendResponse);
    return true; // Keep channel open for async
  }
  
  if (request.action === 'getPageInfo') {
    sendResponse({
      url: window.location.href,
      title: document.title,
      isTwitter: window.location.hostname.includes('twitter.com') || window.location.hostname.includes('x.com')
    });
  }
});

async function postTweet(text) {
  try {
    // Check if logged in
    const isLoggedIn = document.querySelector('[data-testid="SideNav_NewTweet_Button"]') !== null;
    
    if (!isLoggedIn) {
      return { success: false, error: '未登录 Twitter' };
    }
    
    // Click compose button
    const composeBtn = document.querySelector('[data-testid="SideNav_NewTweet_Button"]');
    if (!composeBtn) {
      return { success: false, error: '找不到发推按钮' };
    }
    
    composeBtn.click();
    
    // Wait for editor
    await sleep(1000);
    
    const editor = document.querySelector('[data-testid="tweetTextarea_0"]');
    if (!editor) {
      return { success: false, error: '找不到编辑器' };
    }
    
    // Type text
    editor.focus();
    
    // Use execCommand for better compatibility
    document.execCommand('insertText', false, text);
    
    await sleep(500);
    
    // Click post button
    const postBtn = document.querySelector('[data-testid="tweetButton"]');
    if (!postBtn) {
      return { success: false, error: '找不到发布按钮' };
    }
    
    postBtn.click();
    
    // Wait for post
    await sleep(2000);
    
    // Check for success toast
    const toast = document.querySelector('[data-testid="toast"]');
    if (toast) {
      const toastText = toast.textContent;
      if (toastText.includes('sent') || toastText.includes('发布')) {
        return { success: true };
      }
    }
    
    // Alternative check - editor should close
    const editorStillOpen = document.querySelector('[data-testid="tweetTextarea_0"]');
    if (!editorStillOpen) {
      return { success: true };
    }
    
    return { success: false, error: '无法确认是否发布成功' };
    
  } catch (error) {
    console.error('Post error:', error);
    return { success: false, error: error.message };
  }
}

function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

// Add keyboard shortcut
document.addEventListener('keydown', (e) => {
  // Ctrl/Cmd + Shift + T to open popup
  if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key === 'T') {
    chrome.runtime.sendMessage({ action: 'openPopup' });
  }
});
