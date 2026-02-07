// Twitter Poster Chrome Extension - Popup Script

document.addEventListener('DOMContentLoaded', async () => {
  // DOM Elements
  const tabs = document.querySelectorAll('.tab-btn');
  const tabContents = document.querySelectorAll('.tab-content');
  const tweetText = document.getElementById('tweet-text');
  const charCount = document.getElementById('char-count');
  const threadText = document.getElementById('thread-text');
  const threadCount = document.getElementById('thread-count');
  const btnPost = document.getElementById('btn-post');
  const btnPostThread = document.getElementById('btn-post-thread');
  const btnSaveConfig = document.getElementById('btn-save-config');
  const statusBar = document.getElementById('status-bar');
  const statusText = document.getElementById('status-text');
  const resultArea = document.getElementById('result-area');
  const resultMessage = document.getElementById('result-message');
  
  // Load saved data
  await loadConfig();
  await loadStats();
  
  // Tab switching
  tabs.forEach(tab => {
    tab.addEventListener('click', () => {
      const targetTab = tab.dataset.tab;
      
      tabs.forEach(t => t.classList.remove('active'));
      tabContents.forEach(c => c.classList.remove('active'));
      
      tab.classList.add('active');
      document.getElementById(`${targetTab}-tab`).classList.add('active');
    });
  });
  
  // Character counter for tweet
  tweetText.addEventListener('input', () => {
    const count = tweetText.value.length;
    charCount.textContent = count;
    
    const charCountDiv = charCount.parentElement;
    charCountDiv.classList.remove('warning', 'danger');
    
    if (count > 260) {
      charCountDiv.classList.add('danger');
    } else if (count > 240) {
      charCountDiv.classList.add('warning');
    }
  });
  
  // Thread counter
  threadText.addEventListener('input', () => {
    const lines = threadText.value.split('\n').filter(line => line.trim());
    threadCount.textContent = lines.length;
  });
  
  // Quick actions
  document.getElementById('btn-add-emoji').addEventListener('click', () => {
    const emojis = ['🦞', '🔥', '💯', '🚀', '✨', '👏', '❤️', '👍'];
    const randomEmoji = emojis[Math.floor(Math.random() * emojis.length)];
    insertText(tweetText, randomEmoji);
  });
  
  document.getElementById('btn-add-hashtag').addEventListener('click', () => {
    const hashtags = ['#AI', '#Web3', '#ClawGlasses', '#OpenClaw', '#Tech'];
    const randomTag = hashtags[Math.floor(Math.random() * hashtags.length)];
    insertText(tweetText, ' ' + randomTag);
  });
  
  document.getElementById('btn-schedule').addEventListener('click', () => {
    alert('定时功能开发中...');
  });
  
  // Post single tweet
  btnPost.addEventListener('click', async () => {
    const text = tweetText.value.trim();
    const method = document.getElementById('post-method').value;
    const replyTo = document.getElementById('reply-to').value.trim();
    
    if (!text) {
      showResult('请输入推文内容', 'error');
      return;
    }
    
    if (text.length > 280) {
      showResult('推文超过 280 字符限制', 'error');
      return;
    }
    
    setLoading(btnPost, true);
    setStatus('正在发帖...', 'loading');
    
    try {
      let result;
      
      if (method === 'rapidapi') {
        result = await postWithRapidAPI(text, replyTo);
      } else {
        result = await postWithBrowser(text);
      }
      
      if (result.success) {
        showResult('✅ 推文发布成功！', 'success');
        tweetText.value = '';
        charCount.textContent = '0';
        await updateStats();
      } else {
        showResult('❌ ' + (result.error || '发帖失败'), 'error');
      }
    } catch (error) {
      showResult('❌ 错误: ' + error.message, 'error');
    } finally {
      setLoading(btnPost, false);
      setStatus('就绪', '');
    }
  });
  
  // Post thread
  btnPostThread.addEventListener('click', async () => {
    const text = threadText.value.trim();
    const delay = parseInt(document.getElementById('thread-delay').value) || 10;
    
    if (!text) {
      showResult('请输入推文内容', 'error');
      return;
    }
    
    const tweets = text.split('\n').filter(line => line.trim());
    
    if (tweets.length === 0) {
      showResult('请输入至少一条推文', 'error');
      return;
    }
    
    if (tweets.some(t => t.length > 280)) {
      showResult('有推文超过 280 字符限制', 'error');
      return;
    }
    
    setLoading(btnPostThread, true);
    setStatus(`正在发布 ${tweets.length} 条推文...`, 'loading');
    
    try {
      const result = await postThread(tweets, delay);
      
      if (result.success) {
        showResult(`✅ 成功发布 ${result.posted}/${tweets.length} 条推文`, 'success');
        threadText.value = '';
        threadCount.textContent = '0';
        await updateStats();
      } else {
        showResult('❌ ' + (result.error || '发布失败'), 'error');
      }
    } catch (error) {
      showResult('❌ 错误: ' + error.message, 'error');
    } finally {
      setLoading(btnPostThread, false);
      setStatus('就绪', '');
    }
  });
  
  // Save config
  btnSaveConfig.addEventListener('click', async () => {
    const config = {
      rapidapiKey: document.getElementById('rapidapi-key').value.trim(),
      rapidapiHost: document.getElementById('rapidapi-host').value.trim() || 'twitter-api45.p.rapidapi.com'
    };
    
    await chrome.storage.local.set({ twitterPosterConfig: config });
    
    const status = document.getElementById('config-status');
    status.textContent = '✅ 配置已保存';
    status.className = 'config-status success';
    
    setTimeout(() => {
      status.textContent = '';
      status.className = 'config-status';
    }, 3000);
  });
  
  // Clear data
  document.getElementById('btn-clear-data').addEventListener('click', async () => {
    if (confirm('确定要清除所有数据吗？')) {
      await chrome.storage.local.remove(['twitterPosterConfig', 'twitterPosterStats']);
      location.reload();
    }
  });
});

// Helper functions
function insertText(textarea, text) {
  const start = textarea.selectionStart;
  const end = textarea.selectionEnd;
  const value = textarea.value;
  
  textarea.value = value.substring(0, start) + text + value.substring(end);
  textarea.selectionStart = textarea.selectionEnd = start + text.length;
  textarea.focus();
}

function setLoading(button, loading) {
  const text = button.querySelector('.btn-text');
  const spinner = button.querySelector('.spinner');
  
  button.disabled = loading;
  text.style.display = loading ? 'none' : 'inline';
  spinner.style.display = loading ? 'inline' : 'none';
}

function setStatus(text, type) {
  const statusBar = document.getElementById('status-bar');
  const statusText = document.getElementById('status-text');
  
  statusText.textContent = text;
  statusBar.className = 'status-bar ' + type;
}

function showResult(message, type) {
  const resultArea = document.getElementById('result-area');
  const resultMessage = document.getElementById('result-message');
  
  resultMessage.textContent = message;
  resultArea.className = 'result-area ' + type;
  resultArea.style.display = 'block';
  
  setTimeout(() => {
    resultArea.style.display = 'none';
  }, 5000);
}

async function loadConfig() {
  const { twitterPosterConfig } = await chrome.storage.local.get('twitterPosterConfig');
  
  if (twitterPosterConfig) {
    document.getElementById('rapidapi-key').value = twitterPosterConfig.rapidapiKey || '';
    document.getElementById('rapidapi-host').value = twitterPosterConfig.rapidapiHost || 'twitter-api45.p.rapidapi.com';
  }
}

async function loadStats() {
  const { twitterPosterStats } = await chrome.storage.local.get('twitterPosterStats');
  const stats = twitterPosterStats || { today: 0, total: 0, lastPost: null };
  
  // Check if today is a new day
  const today = new Date().toDateString();
  if (stats.lastDate !== today) {
    stats.today = 0;
    stats.lastDate = today;
    await chrome.storage.local.set({ twitterPosterStats: stats });
  }
  
  document.getElementById('stat-today').textContent = stats.today;
  document.getElementById('stat-total').textContent = stats.total;
  document.getElementById('stat-last').textContent = stats.lastPost 
    ? new Date(stats.lastPost).toLocaleString()
    : '-';
}

async function updateStats() {
  const { twitterPosterStats } = await chrome.storage.local.get('twitterPosterStats');
  const stats = twitterPosterStats || { today: 0, total: 0, lastPost: null, lastDate: new Date().toDateString() };
  
  stats.today++;
  stats.total++;
  stats.lastPost = new Date().toISOString();
  
  await chrome.storage.local.set({ twitterPosterStats: stats });
  await loadStats();
}

// API functions
async function postWithRapidAPI(text, replyTo = '') {
  const { twitterPosterConfig } = await chrome.storage.local.get('twitterPosterConfig');
  
  if (!twitterPosterConfig || !twitterPosterConfig.rapidapiKey) {
    return { success: false, error: 'RapidAPI Key 未配置' };
  }
  
  try {
    const response = await fetch(`https://${twitterPosterConfig.rapidapiHost}/tweet.php`, {
      method: 'POST',
      headers: {
        'X-RapidAPI-Key': twitterPosterConfig.rapidapiKey,
        'X-RapidAPI-Host': twitterPosterConfig.rapidapiHost,
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({
        text: text,
        reply_to: replyTo
      })
    });
    
    const data = await response.json();
    
    if (response.ok) {
      return { success: true, data };
    } else {
      return { success: false, error: data.message || 'API 错误' };
    }
  } catch (error) {
    return { success: false, error: error.message };
  }
}

async function postWithBrowser(text) {
  // Send message to content script
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  
  if (!tab.url.includes('twitter.com') && !tab.url.includes('x.com')) {
    return { success: false, error: '请先打开 Twitter 页面' };
  }
  
  try {
    const result = await chrome.tabs.sendMessage(tab.id, {
      action: 'postTweet',
      text: text
    });
    
    return result;
  } catch (error) {
    return { success: false, error: '无法与页面通信: ' + error.message };
  }
}

async function postThread(tweets, delay) {
  const { twitterPosterConfig } = await chrome.storage.local.get('twitterPosterConfig');
  const method = document.getElementById('post-method').value;
  
  let lastTweetId = null;
  let posted = 0;
  
  for (let i = 0; i < tweets.length; i++) {
    let result;
    
    if (method === 'rapidapi') {
      result = await postWithRapidAPI(tweets[i], lastTweetId);
    } else {
      result = await postWithBrowser(tweets[i]);
    }
    
    if (result.success) {
      posted++;
      if (result.data && result.data.tweet_id) {
        lastTweetId = result.data.tweet_id;
      }
      
      // Update status
      setStatus(`已发布 ${i + 1}/${tweets.length}...`, 'loading');
      
      // Delay between posts
      if (i < tweets.length - 1) {
        await sleep(delay * 1000);
      }
    } else {
      return { success: false, error: result.error, posted };
    }
  }
  
  return { success: true, posted };
}

function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}
