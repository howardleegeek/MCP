#!/usr/bin/env python3
"""
Mira - Twitter 账号信息提取工具
专门用于分析 @miraglasses 及类似账号
"""

import asyncio
import json
import re
from datetime import datetime
from typing import Dict, List, Optional
from dataclasses import dataclass, asdict
from pathlib import Path

@dataclass
class TwitterProfile:
    """Twitter 账号资料"""
    username: str
    display_name: str
    bio: str
    location: str
    website: str
    followers_count: int
    following_count: int
    tweets_count: int
    joined_date: str
    verified: bool
    profile_image: str
    banner_image: str

@dataclass
class Tweet:
    """推文数据结构"""
    id: str
    text: str
    created_at: str
    likes: int
    retweets: int
    replies: int
    views: int
    is_reply: bool
    is_retweet: bool
    media_urls: List[str]

class MiraAnalyzer:
    """Mira 账号分析器"""
    
    def __init__(self, username: str):
        self.username = username.replace('@', '')
        self.data_dir = Path(f"mira_data/{self.username}")
        self.data_dir.mkdir(parents=True, exist_ok=True)
    
    async def analyze(self) -> Dict:
        """完整分析账号"""
        print(f"🦞 Mira 正在分析 @{self.username}...\n")
        
        results = {
            "username": self.username,
            "analyzed_at": datetime.now().isoformat(),
            "profile": None,
            "tweets": [],
            "analysis": {}
        }
        
        # 1. 获取资料
        print("📊 获取账号资料...")
        profile = await self._get_profile()
        if profile:
            results["profile"] = asdict(profile)
            print(f"  ✅ 名称: {profile.display_name}")
            print(f"  ✅ 粉丝: {profile.followers_count:,}")
            print(f"  ✅ 推文: {profile.tweets_count:,}")
        
        # 2. 获取推文
        print("\n📝 获取最近推文...")
        tweets = await self._get_tweets(count=50)
        results["tweets"] = [asdict(t) for t in tweets]
        print(f"  ✅ 获取 {len(tweets)} 条推文")
        
        # 3. 分析数据
        print("\n🔍 分析数据...")
        analysis = self._analyze_data(profile, tweets)
        results["analysis"] = analysis
        
        # 4. 保存结果
        self._save_results(results)
        
        # 5. 生成报告
        self._generate_report(results)
        
        return results
    
    async def _get_profile(self) -> Optional[TwitterProfile]:
        """获取账号资料 - 使用多种方法"""
        # 方法1: RapidAPI
        profile = await self._get_profile_rapidapi()
        if profile:
            return profile
        
        # 方法2: Nitter
        profile = await self._get_profile_nitter()
        if profile:
            return profile
        
        # 方法3: 浏览器模拟
        profile = await self._get_profile_browser()
        return profile
    
    async def _get_profile_rapidapi(self) -> Optional[TwitterProfile]:
        """使用 RapidAPI 获取资料"""
        try:
            import httpx
            
            # 读取配置
            config_file = Path.home() / ".twitter-poster" / "config.json"
            if not config_file.exists():
                return None
            
            with open(config_file) as f:
                config = json.load(f)
            
            api_key = config.get("rapidapi_key", "")
            api_host = config.get("rapidapi_host", "twitter-api45.p.rapidapi.com")
            
            if not api_key:
                return None
            
            url = f"https://{api_host}/screenname.php?screenname={self.username}"
            
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    url,
                    headers={
                        "X-RapidAPI-Key": api_key,
                        "X-RapidAPI-Host": api_host
                    },
                    timeout=30
                )
                
                if response.status_code == 200:
                    data = response.json()
                    return TwitterProfile(
                        username=self.username,
                        display_name=data.get("name", ""),
                        bio=data.get("description", ""),
                        location=data.get("location", ""),
                        website=data.get("url", ""),
                        followers_count=int(data.get("subscribers", 0)),
                        following_count=int(data.get("subscriptions", 0)),
                        tweets_count=int(data.get("tweets", 0)),
                        joined_date=data.get("joined", ""),
                        verified=data.get("verified", False),
                        profile_image=data.get("avatar", ""),
                        banner_image=data.get("header", "")
                    )
        except Exception as e:
            print(f"  ⚠️  RapidAPI 失败: {e}")
        
        return None
    
    async def _get_profile_nitter(self) -> Optional[TwitterProfile]:
        """使用 Nitter 获取资料"""
        # Nitter 实例列表
        instances = [
            "https://nitter.privacydev.net",
            "https://nitter.it",
            "https://nitter.cz",
        ]
        
        for instance in instances:
            try:
                import urllib.request
                import ssl
                
                url = f"{instance}/{self.username}"
                
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                
                req = urllib.request.Request(
                    url,
                    headers={"User-Agent": "Mozilla/5.0"}
                )
                
                with urllib.request.urlopen(req, context=ctx, timeout=10) as response:
                    html = response.read().decode('utf-8')
                    
                    # 解析 HTML 提取信息
                    profile = self._parse_nitter_html(html)
                    if profile:
                        return profile
                        
            except Exception as e:
                continue
        
        return None
    
    def _parse_nitter_html(self, html: str) -> Optional[TwitterProfile]:
        """解析 Nitter HTML"""
        try:
            # 提取显示名称
            name_match = re.search(r'<a class="profile-card-fullname"[^>]*>([^<]+)</a>', html)
            name = name_match.group(1).strip() if name_match else self.username
            
            # 提取 Bio
            bio_match = re.search(r'<div class="profile-bio">(.*?)</div>', html, re.DOTALL)
            bio = re.sub(r'<[^>]+>', '', bio_match.group(1)).strip() if bio_match else ""
            
            # 提取统计
            stats_pattern = r'<div class="profile-stat-num">([^<]+)</div>[^<]*<div class="profile-stat-header">([^<]+)</div>'
            stats = re.findall(stats_pattern, html)
            
            tweets_count = 0
            followers_count = 0
            following_count = 0
            
            for num, header in stats:
                num = num.replace(',', '').replace('K', '000').replace('M', '000000')
                if 'tweets' in header.lower():
                    tweets_count = int(num)
                elif 'followers' in header.lower():
                    followers_count = int(num)
                elif 'following' in header.lower():
                    following_count = int(num)
            
            return TwitterProfile(
                username=self.username,
                display_name=name,
                bio=bio,
                location="",
                website="",
                followers_count=followers_count,
                following_count=following_count,
                tweets_count=tweets_count,
                joined_date="",
                verified=False,
                profile_image="",
                banner_image=""
            )
        except Exception:
            return None
    
    async def _get_profile_browser(self) -> Optional[TwitterProfile]:
        """使用浏览器模拟获取"""
        # 需要 Playwright，这里简化处理
        return None
    
    async def _get_tweets(self, count: int = 50) -> List[Tweet]:
        """获取推文"""
        tweets = []
        
        # 方法1: RapidAPI
        tweets = await self._get_tweets_rapidapi(count)
        if tweets:
            return tweets
        
        # 方法2: Nitter RSS
        tweets = await self._get_tweets_nitter(count)
        return tweets
    
    async def _get_tweets_rapidapi(self, count: int) -> List[Tweet]:
        """使用 RapidAPI 获取推文"""
        try:
            import httpx
            
            config_file = Path.home() / ".twitter-poster" / "config.json"
            with open(config_file) as f:
                config = json.load(f)
            
            api_key = config.get("rapidapi_key", "")
            api_host = config.get("rapidapi_host", "twitter-api45.p.rapidapi.com")
            
            if not api_key:
                return []
            
            url = f"https://{api_host}/timeline.php?screenname={self.username}&limit={count}"
            
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    url,
                    headers={
                        "X-RapidAPI-Key": api_key,
                        "X-RapidAPI-Host": api_host
                    }
                )
                
                if response.status_code == 200:
                    data = response.json()
                    tweets = []
                    
                    for t in data.get("timeline", []):
                        tweets.append(Tweet(
                            id=t.get("tweet_id", ""),
                            text=t.get("text", ""),
                            created_at=t.get("created_at", ""),
                            likes=int(t.get("favorites", 0)),
                            retweets=int(t.get("retweets", 0)),
                            replies=int(t.get("replies", 0)),
                            views=int(t.get("views", 0)),
                            is_reply=bool(t.get("replying_to")),
                            is_retweet=bool(t.get("retweeted_status")),
                            media_urls=[]
                        ))
                    
                    return tweets
        except Exception as e:
            print(f"  ⚠️  RapidAPI 获取推文失败: {e}")
        
        return []
    
    async def _get_tweets_nitter(self, count: int) -> List[Tweet]:
        """使用 Nitter RSS 获取推文"""
        # 实现 RSS 解析
        return []
    
    def _analyze_data(self, profile: TwitterProfile, tweets: List[Tweet]) -> Dict:
        """分析数据"""
        analysis = {
            "account_type": "unknown",
            "activity_level": "low",
            "content_categories": [],
            "best_performing": None,
            "posting_pattern": {},
            "engagement_rate": 0.0
        }
        
        if not profile or not tweets:
            return analysis
        
        # 分析账号类型
        if profile.verified:
            analysis["account_type"] = "verified"
        elif profile.followers_count > 100000:
            analysis["account_type"] = "influencer"
        elif profile.followers_count > 10000:
            analysis["account_type"] = "micro_influencer"
        else:
            analysis["account_type"] = "regular"
        
        # 分析活跃度
        if len(tweets) >= 30:
            analysis["activity_level"] = "high"
        elif len(tweets) >= 10:
            analysis["activity_level"] = "medium"
        
        # 分析互动率
        if tweets:
            total_likes = sum(t.likes for t in tweets)
            avg_likes = total_likes / len(tweets)
            if profile.followers_count > 0:
                analysis["engagement_rate"] = round((avg_likes / profile.followers_count) * 100, 2)
        
        # 找出最佳推文
        if tweets:
            best = max(tweets, key=lambda t: t.likes + t.retweets * 2)
            analysis["best_performing"] = {
                "text": best.text[:100] + "...",
                "likes": best.likes,
                "retweets": best.retweets
            }
        
        return analysis
    
    def _save_results(self, results: Dict):
        """保存结果"""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        file_path = self.data_dir / f"analysis_{timestamp}.json"
        
        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(results, f, indent=2, ensure_ascii=False)
        
        print(f"\n💾 数据已保存: {file_path}")
    
    def _generate_report(self, results: Dict):
        """生成报告"""
        report_path = self.data_dir / "report.md"
        
        profile = results.get("profile", {})
        analysis = results.get("analysis", {})
        tweets = results.get("tweets", [])
        
        report = f"""# @{self.username} 账号分析报告

**分析时间**: {results['analyzed_at']}

---

## 📊 账号概况

| 指标 | 数值 |
|------|------|
| **名称** | {profile.get('display_name', 'N/A')} |
| **用户名** | @{self.username} |
| **粉丝数** | {profile.get('followers_count', 0):,} |
| **关注数** | {profile.get('following_count', 0):,} |
| **推文数** | {profile.get('tweets_count', 0):,} |
| **认证状态** | {'✅ 已认证' if profile.get('verified') else '❌ 未认证'} |
| **账号类型** | {analysis.get('account_type', 'unknown')} |
| **活跃度** | {analysis.get('activity_level', 'unknown')} |
| **互动率** | {analysis.get('engagement_rate', 0)}% |

---

## 📝 简介

{profile.get('bio', '无')}

---

## 📈 最佳表现推文

"""
        
        if analysis.get("best_performing"):
            best = analysis["best_performing"]
            report += f"""
**内容**: {best['text']}

**数据**:
- 👍 点赞: {best['likes']}
- 🔄 转发: {best['retweets']}

---
"""
        
        report += f"""

## 📋 最近推文 ({len(tweets)} 条)

"""
        
        for i, tweet in enumerate(tweets[:10], 1):
            report += f"""
### [{i}] {tweet['created_at']}

{tweet['text'][:200]}...

👍 {tweet['likes']} | 🔄 {tweet['retweets']} | 💬 {tweet['replies']}

---
"""
        
        with open(report_path, 'w', encoding='utf-8') as f:
            f.write(report)
        
        print(f"📄 报告已生成: {report_path}")


# ========== 主程序 ==========

async def main():
    """主函数"""
    import sys
    
    username = sys.argv[1] if len(sys.argv) > 1 else "miraglasses"
    
    print("=" * 70)
    print("🦞 Mira - Twitter 账号分析工具")
    print("=" * 70)
    print()
    
    analyzer = MiraAnalyzer(username)
    results = await analyzer.analyze()
    
    print("\n" + "=" * 70)
    print("✅ 分析完成！")
    print(f"📁 数据保存位置: mira_data/{username}/")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(main())
