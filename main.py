from playwright.async_api import async_playwright
import asyncio
import os
import json
import time
import requests
from datetime import datetime
from dotenv import load_dotenv
import signal
import sys
import logging

# Load environment variables from .env file
load_dotenv()

# Configure logging to suppress broken pipe errors
logging.getLogger('asyncio').setLevel(logging.ERROR)

# Suppress asyncio broken pipe warnings
import warnings
warnings.filterwarnings("ignore", category=RuntimeWarning, module="asyncio")

# Configuration
BROWSER_OPEN_TIME = 3600
REFRESH_INTERVAL = 5  # seconds between parallel checks
MAX_REFRESH_ATTEMPTS = 3600  # maximum refresh cycles

# Telegram Bot Configuration
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# Global variables for graceful shutdown
shutdown_requested = False
context = None
product_pages = []

# Product Links
# Load product links from JSON file
def load_product_links():
    """Load product links from products.json file"""
    try:
        with open('products.json', 'r') as file:
            return json.load(file)
    except FileNotFoundError:
        print("❌ products.json file not found!")
        return []
    except json.JSONDecodeError:
        print("❌ Error parsing products.json file!")
        return []
    except Exception as e:
        print(f"❌ Error loading products.json: {e}")
        return []

PRODUCT_LINKS = load_product_links()

# Global monitoring status
monitoring_status = {}

def signal_handler(signum, frame):
    """Handle SIGINT (Ctrl+C) gracefully"""
    global shutdown_requested
    print(f"\n⚠️ Received signal {signum}. Initiating graceful shutdown...")
    shutdown_requested = True

def send_telegram_message(message):
    """Send a message via Telegram bot"""
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        data = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": message,
            "parse_mode": "HTML"
        }
        response = requests.post(url, data=data, timeout=10)
        if response.status_code == 200:
            print(f"✅ Telegram notification sent: {message[:50]}...")
        else:
            print(f"❌ Failed to send Telegram message. Status: {response.status_code}")
    except Exception as e:
        print(f"❌ Error sending Telegram message: {e}")

def get_product_name_from_link(link, index):
    """Extract product name from URL"""
    try:
        # Extract the product path from the URL
        if "/p/" in link:
            product_path = link.split("/p/")[0].split("/")[-1]
        else:
            product_path = link.split("/")[-1].split("?")[0]
        
        # Clean up the product path and convert to readable name
        product_name = product_path.replace("-", " ").title()
        
        # Return cleaned product name or generic name as fallback
        if product_name and len(product_name) > 5:
            return product_name
        else:
            return f"Product {index+1}"
            
    except Exception as e:
        print(f"❌ Error extracting product name from link: {e}")
        return f"Product {index+1}"

async def check_buy_now_button(page, product_name):
    """Check if 'Buy now' button is present on the page"""
    try:
        # Check if shutdown is requested
        if shutdown_requested:
            return False
            
        # Wait for page to be fully loaded
        await page.wait_for_load_state("domcontentloaded", timeout=10000)
        await page.wait_for_timeout(2000)  # Additional wait for dynamic content
        
        # Multiple selectors to find the "Buy now" button
        buy_now_selectors = [
            # The specific selector from your requirement
            "div.css-175oi2r div[dir='auto']:text('Buy now')",
            # Generic selectors as fallback
            "//div[contains(text(), 'Buy now')]",
            "//div[normalize-space(text())='Buy now']",
            "//button[contains(text(), 'Buy now')]",
            "//span[contains(text(), 'Buy now')]",
            # CSS selectors
            "[style*='background-color: rgb(255, 194, 0)'] div:has-text('Buy now')",
            "div[style*='background-color: rgb(255, 194, 0)'] div",
            # More generic
            "*:has-text('Buy now')"
        ]
        
        for selector in buy_now_selectors:
            if shutdown_requested:
                return False
            try:
                elements = await page.query_selector_all(selector)
                for element in elements:
                    if element and await element.is_visible():
                        text_content = await element.text_content()
                        if text_content and "buy now" in text_content.lower():
                            return True
            except Exception:
                continue
        
        return False
        
    except Exception as e:
        if not shutdown_requested:
            print(f"❌ Error checking buy now button for {product_name}: {e}")
        return False

async def check_single_product(page, link, name, cycle_count):
    """Check a single product page for buy now button"""
    global monitoring_status
    
    try:
        if shutdown_requested:
            return {"name": name, "found": False, "shutdown": True}
            
        if monitoring_status[name]["found"]:
            return {"name": name, "found": True, "already_found": True}
        
        print(f"  🔍 Checking {name}")
        
        # Reload the page
        await page.reload(wait_until="domcontentloaded", timeout=15000)
        
        if shutdown_requested:
            return {"name": name, "found": False, "shutdown": True}
        
        # Check for buy now button
        if await check_buy_now_button(page, name):
            if not monitoring_status[name]["found"]:  # Double-check to avoid duplicate notifications
                monitoring_status[name]["found"] = True
                monitoring_status[name]["attempts"] = cycle_count
                
                # Send success notification
                message = f"🎉 <b>PRODUCT AVAILABLE!</b>\n\n" \
                         f"📱 Product: {name}\n" \
                         f"🔗 Link: {link}\n" \
                         f"⏰ Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n" \
                         f"📊 Found after {cycle_count} attempts\n\n" \
                         f"🚀 The 'Buy now' button is now available!"
                
                send_telegram_message(message)
                print(f"  🎉 SUCCESS: {name} is available!")
                return {"name": name, "found": True, "already_found": False}
        
        return {"name": name, "found": False, "already_found": False}
        
    except Exception as e:
        if not shutdown_requested:
            print(f"  ❌ Error checking {name}: {str(e)[:100]}")
        return {"name": name, "found": False, "already_found": False, "error": str(e)}

async def check_login_status(page):
    """Check if user is logged in"""
    try:
        if shutdown_requested:
            return False
            
        await page.wait_for_load_state("domcontentloaded")
        await page.wait_for_timeout(3000)  # Increased wait time for better detection
        
        # Multiple login indicators - more comprehensive list
        logged_in_selectors = [
            # Account related elements
            "//div[contains(text(), 'My Account')]",
            "//a[contains(text(), 'My Account')]",
            "//span[contains(@class, 'nameSection')]",
            "//div[@data-tkid='displayName']",
            "div[data-tkid='displayName']",
            "//div[contains(text(), 'Logout')]",
            "//a[contains(text(), 'Logout')]",
            # Profile/User name elements
            "//div[contains(@class, 'userName')]",
            "//span[contains(@class, 'userName')]",
            "//div[contains(@class, 'profile')]",
            # Cart with user context
            "//div[contains(@class, 'cart')]//span[contains(text(), 'My Cart')]",
            # Wishlist elements
            "//div[contains(@class, 'wishlist')]",
            "//a[contains(@href, 'wishlist')]",
            # Order related elements
            "//div[contains(text(), 'Orders')]",
            "//a[contains(text(), 'Orders')]",
            # More generic user indicators
            "//div[contains(@class, 'user')]",
            "//span[contains(@class, 'user')]"
        ]
        
        for selector in logged_in_selectors:
            if shutdown_requested:
                return False
            try:
                element = await page.query_selector(selector)
                if element and await element.is_visible():
                    text = await element.text_content()
                    if text and text.strip().lower() not in ['login', 'sign in', 'sign up', 'register']:
                        print(f"✅ Login detected - Found: {text.strip()}")
                        return True
            except:
                continue
        
        # Additional check: Look for absence of login button
        login_indicators = [
            "//button[contains(text(), 'Login')]",
            "//a[contains(text(), 'Login')]",
            "//div[contains(text(), 'Login')]",
            "//span[contains(text(), 'Login')]"
        ]
        
        login_button_found = False
        for selector in login_indicators:
            try:
                element = await page.query_selector(selector)
                if element and await element.is_visible():
                    login_button_found = True
                    break
            except:
                continue
        
        # If no login button is found, user might be logged in
        if not login_button_found:
            print("✅ Login detected - No login button found (likely logged in)")
            return True
        
        return False
        
    except Exception as e:
        if not shutdown_requested:
            print(f"❌ Error checking login status: {e}")
        return False

async def perform_login(page):
    """Perform login process"""
    try:
        if shutdown_requested:
            return False
            
        # Look for login button
        login_button = await page.query_selector("text=Login")
        if not login_button:
            login_button = await page.query_selector("a[href*='login']")
        
        if login_button and await login_button.is_visible():
            await login_button.click()
            print("✅ Clicked on Login button")
            await page.wait_for_load_state("domcontentloaded")
            await page.wait_for_timeout(2000)
            
            if shutdown_requested:
                return False
            
            # Enter phone number
            phone_input = await page.query_selector("input[maxlength='10']")
            if not phone_input:
                phone_input = await page.query_selector("input[type='tel']")
            
            if phone_input:
                phone_number = input("📱 Enter your phone number (10 digits): ").strip()
                if len(phone_number) == 10 and phone_number.isdigit():
                    await phone_input.fill(phone_number)
                    print(f"✅ Entered phone number: {phone_number}")
                    
                    if shutdown_requested:
                        return False
                    
                    # Click Request OTP
                    otp_button = await page.query_selector("button[type='submit']")
                    if otp_button:
                        await otp_button.click()
                        print("✅ Clicked on Request OTP button")
                        await page.wait_for_timeout(3000)
                        
                        if shutdown_requested:
                            return False
                        
                        # Enter OTP
                        otp = input("🔐 Please enter the 6-digit OTP received: ").strip()
                        if len(otp) == 6 and otp.isdigit():
                            # Try individual OTP fields
                            otp_inputs = await page.query_selector_all("input[maxlength='1']")
                            if len(otp_inputs) == 6:
                                for i, digit in enumerate(otp):
                                    await otp_inputs[i].fill(digit)
                            else:
                                # Try single OTP field
                                single_otp = await page.query_selector("input[maxlength='6']")
                                if single_otp:
                                    await single_otp.fill(otp)
                            
                            print(f"✅ Entered OTP")
                            
                            if shutdown_requested:
                                return False
                            
                            # Click Verify
                            verify_button = await page.query_selector("button[type='submit']")
                            if verify_button:
                                await verify_button.click()
                                print("✅ Clicked on Verify button")
                                await page.wait_for_timeout(5000)
                                
                                if await check_login_status(page):
                                    print("✅ Login successful!")
                                    return True
        
        return False
        
    except Exception as e:
        if not shutdown_requested:
            print(f"❌ Error during login: {e}")
        return False

async def load_session_data(page, session_dir):
    """Load existing session data including cookies and local storage"""
    try:
        if shutdown_requested:
            return False
            
        data_dir = os.path.join(session_dir, "session_data")
        cookies_file = os.path.join(data_dir, "cookies.json")
        local_storage_file = os.path.join(data_dir, "localStorage.json")
        
        # Check if session data exists
        if not os.path.exists(cookies_file) or not os.path.exists(local_storage_file):
            return False
            
        # Load cookies
        with open(cookies_file, "r") as f:
            cookies = json.load(f)
        
        # Add cookies to the page context
        await page.context.add_cookies(cookies)
        
        # Load local storage
        with open(local_storage_file, "r") as f:
            local_storage_data = f.read()
        
        # Set local storage
        await page.evaluate(f"() => {{ const data = {local_storage_data}; for (const key in data) {{ localStorage.setItem(key, data[key]); }} }}")
        
        print("✅ Session data loaded successfully!")
        return True
        
    except Exception as e:
        if not shutdown_requested:
            print(f"⚠️ Warning: Could not load session data: {e}")
        return False

async def save_session_data(page, session_dir):
    """Save session data including cookies and local storage"""
    try:
        if shutdown_requested:
            print("⚠️ Skipping session save due to shutdown request")
            return
            
        # Create session directory if it doesn't exist
        os.makedirs(session_dir, exist_ok=True)
        data_dir = os.path.join(session_dir, "session_data")
        os.makedirs(data_dir, exist_ok=True)
        
        # Save cookies
        cookies = await page.context.cookies()
        with open(os.path.join(data_dir, "cookies.json"), "w") as f:
            json.dump(cookies, f, indent=2)
        
        # Save local storage
        local_storage = await page.evaluate("() => JSON.stringify(localStorage)")
        with open(os.path.join(data_dir, "localStorage.json"), "w") as f:
            f.write(local_storage)
        
        print("✅ Session data saved successfully!")
        
    except Exception as e:
        if not shutdown_requested:
            print(f"⚠️ Warning: Could not save session data: {e}")

async def cleanup_resources():
    """Clean up browser resources gracefully"""
    global context, product_pages
    
    print("🧹 Cleaning up resources...")
    
    # Close all product pages
    for page, _, _ in product_pages:
        try:
            if not page.is_closed():
                await page.close()
        except Exception as e:
            # Suppress expected errors during cleanup
            error_msg = str(e).lower()
            if not any(phrase in error_msg for phrase in ["broken pipe", "connection closed", "target closed", "browser has been closed"]):
                print(f"⚠️ Warning: Error closing page: {e}")
    
    # Close browser context with timeout
    if context:
        try:
            # Use asyncio.wait_for with timeout to prevent hanging
            await asyncio.wait_for(context.close(), timeout=5.0)
            print("✅ Browser context closed")
        except asyncio.TimeoutError:
            print("⚠️ Browser context close timed out, forcing cleanup")
        except Exception as e:
            # Suppress expected errors during cleanup
            error_msg = str(e).lower()
            if not any(phrase in error_msg for phrase in ["broken pipe", "connection closed", "target closed", "browser has been closed"]):
                print(f"⚠️ Warning: Error closing context: {e}")
    
    # Clear global variables
    product_pages = []
    context = None

async def interruptible_sleep(duration):
    """Sleep that can be interrupted by shutdown signal"""
    for _ in range(duration):
        if shutdown_requested:
            return
        await asyncio.sleep(1)

async def main():
    global monitoring_status, context, product_pages, shutdown_requested
    
    # Set up signal handlers for graceful shutdown
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    try:
        # Validate Telegram configuration
        if not TELEGRAM_BOT_TOKEN or TELEGRAM_BOT_TOKEN == "YOUR_BOT_TOKEN_HERE":
            print("❌ Please configure your Telegram bot token and chat ID!")
            print("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in your .env file")
            return
        
        # Session directory
        session_dir = "./flipkart_session"
        
        async with async_playwright() as p:
            # Launch browser with persistent context to maintain session
            print("🌐 Launching browser with persistent session...")
            
            if os.path.exists(session_dir):
                print("✅ Using existing session data from", session_dir)
                print("🔄 Session will be automatically restored if user was previously logged in")
                context = await p.chromium.launch_persistent_context(
                    user_data_dir=session_dir,
                    headless=False,  # Set to True for headless operation
                    args=[
                        "--disable-blink-features=AutomationControlled",
                        "--disable-dev-shm-usage",
                        "--no-sandbox",
                        "--disable-web-security",
                        "--disable-features=VizDisplayCompositor"
                    ]
                )
            else:
                print("📁 Creating new session...")
                context = await p.chromium.launch_persistent_context(
                    user_data_dir=session_dir,
                    headless=False,
                    args=[
                        "--disable-blink-features=AutomationControlled",
                        "--disable-dev-shm-usage",
                        "--no-sandbox",
                        "--disable-web-security",
                        "--disable-features=VizDisplayCompositor"
                    ]
                )
            
            if shutdown_requested:
                await cleanup_resources()
                return
            
            # Get or create main page
            pages = context.pages
            if pages:
                main_page = pages[0]
            else:
                main_page = await context.new_page()
            
            # Navigate to Flipkart first
            print("📱 Loading Flipkart...")
            await main_page.goto("https://www.flipkart.com")
            
            if shutdown_requested:
                await cleanup_resources()
                return
            
            # Check login status first
            is_logged_in = await check_login_status(main_page)
            
            if is_logged_in:
                print("✅ Already logged in! Session is active.")
            else:
                # Only ask for login if user is not logged in
                print("🔐 Not logged in. Would you like to login? (y/n): ", end="")
                try:
                    user_input = input().lower()
                    if user_input == 'y' and not shutdown_requested:
                        if await perform_login(main_page):
                            await save_session_data(main_page, session_dir)
                            print("✅ Login successful! Session saved for future use.")
                        else:
                            print("⚠️ Login failed. Continuing without login...")
                    else:
                        print("⚠️ Continuing without login...")
                except (EOFError, KeyboardInterrupt):
                    shutdown_requested = True
                    print("\n⚠️ Input interrupted. Shutting down...")
                    await cleanup_resources()
                    return
            
            if shutdown_requested:
                await cleanup_resources()
                return
            
            # Send start notification
            start_message = f"🚀 <b>FLIPKART PARALLEL MONITORING STARTED</b>\n\n" \
                           f"📊 Monitoring {len(PRODUCT_LINKS)} products\n" \
                           f"⏰ Started at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n" \
                           f"🔄 Parallel check interval: {REFRESH_INTERVAL} seconds\n" \
                           f"⏳ Max cycles: {MAX_REFRESH_ATTEMPTS}\n" \
                           f"⚡ All products checked simultaneously!"
            
            send_telegram_message(start_message)
            
            # Create pages for each product and navigate to them
            product_pages = []
            print("\n📄 Setting up product pages...")
            
            for i, link in enumerate(PRODUCT_LINKS):
                if shutdown_requested:
                    break
                    
                name = get_product_name_from_link(link, i)
                print(f"  📱 Loading {name}...")
                
                try:
                    # Create new page for each product
                    page = await context.new_page()
                    await page.goto(link, wait_until="domcontentloaded", timeout=30000)
                    product_pages.append((page, link, name))
                    print(f"  ✅ Page ready for {name}")
                except Exception as e:
                    print(f"  ❌ Failed to load {name}: {str(e)[:100]}")
            
            if shutdown_requested:
                await cleanup_resources()
                return
            
            if not product_pages:
                print("❌ No product pages could be loaded. Exiting...")
                await cleanup_resources()
                return
            
            # Initialize monitoring status
            monitoring_status = {name: {"found": False, "attempts": 0} for _, _, name in product_pages}
            
            print(f"\n🔍 Starting parallel monitoring for {len(product_pages)} products")
            print(f"⚡ All products will be checked simultaneously every {REFRESH_INTERVAL} seconds")
            print("⚠️ Press Ctrl+C to stop monitoring gracefully\n")
            
            # Main monitoring loop
            cycle_count = 0
            max_cycles = MAX_REFRESH_ATTEMPTS
            
            while cycle_count < max_cycles and not shutdown_requested:
                cycle_count += 1
                print(f"\n🔄 Starting parallel monitoring cycle {cycle_count}/{max_cycles}")
                print(f"⏰ Time: {datetime.now().strftime('%H:%M:%S')}")
                
                # Check if all products are found
                all_found = all(status["found"] for status in monitoring_status.values())
                if all_found:
                    print("🎉 All products found! Stopping monitoring.")
                    break
                
                # Create tasks for parallel checking
                tasks = []
                for page, link, name in product_pages:
                    if not monitoring_status[name]["found"] and not shutdown_requested:
                        task = asyncio.create_task(check_single_product(page, link, name, cycle_count))
                        tasks.append(task)
                
                # Wait for all tasks to complete or shutdown
                if tasks and not shutdown_requested:
                    try:
                        results = await asyncio.gather(*tasks, return_exceptions=True)
                        
                        # Process results
                        found_count = 0
                        for result in results:
                            if isinstance(result, dict):
                                if result.get("shutdown"):
                                    break
                                if result.get("found") and not result.get("already_found"):
                                    found_count += 1
                        
                        if found_count > 0:
                            print(f"  ✨ Found {found_count} new product(s) in this cycle!")
                    except Exception as e:
                        if not shutdown_requested:
                            print(f"❌ Error in monitoring cycle: {e}")
                
                if shutdown_requested:
                    break
                
                # Count remaining products
                remaining = sum(1 for status in monitoring_status.values() if not status["found"])
                
                if remaining > 0:
                    print(f"  📊 Still monitoring {remaining} product(s)")
                    
                    # Wait before next cycle
                    if cycle_count < max_cycles and not shutdown_requested:
                        print(f"  ⏳ Waiting {REFRESH_INTERVAL} seconds before next parallel check...")
                        await interruptible_sleep(REFRESH_INTERVAL)
                else:
                    print("🎉 All products found!")
                    break
            
            # Handle shutdown or completion
            if shutdown_requested:
                print("\n⚠️ Monitoring interrupted by user")
                send_telegram_message("⚠️ <b>MONITORING STOPPED</b>\n\nMonitoring was interrupted by user.")
            else:
                # Send timeout notifications for unfound products
                for name, status in monitoring_status.items():
                    if not status["found"]:
                        # Find the link for this product
                        for page, link, product_name in product_pages:
                            if product_name == name:
                                message = f"⚠️ <b>MONITORING TIMEOUT</b>\n\n" \
                                         f"📱 Product: {name}\n" \
                                         f"🔗 Link: {link}\n" \
                                         f"⏰ Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n" \
                                         f"📊 Cycles completed: {cycle_count}\n\n" \
                                         f"❌ 'Buy now' button not found after {cycle_count} cycles."
                                
                                send_telegram_message(message)
                                print(f"⚠️ TIMEOUT: {name} not found after {cycle_count} cycles")
                                break
            
            # Save session before closing
            if not shutdown_requested:
                await save_session_data(main_page, session_dir)
            
            # Send completion message
            completion_message = f"🏁 <b>MONITORING COMPLETED</b>\n\n" \
                               f"⏰ Ended at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
            
            found_products = [name for name, status in monitoring_status.items() if status["found"]]
            not_found_products = [name for name, status in monitoring_status.items() if not status["found"]]
            
            if found_products:
                completion_message += f"✅ Found ({len(found_products)}):\n"
                for product in found_products:
                    completion_message += f"  • {product}\n"
            
            if not_found_products:
                completion_message += f"\n❌ Not found ({len(not_found_products)}):\n"
                for product in not_found_products:
                    completion_message += f"  • {product}\n"
            
            send_telegram_message(completion_message)
            
            print("\n🏁 Monitoring completed")
            
            if not shutdown_requested:
                print(f"💤 Keeping browser open for {30} seconds for inspection...")
                await interruptible_sleep(30)
            
            # Clean up resources
            await cleanup_resources()
    
    except KeyboardInterrupt:
        print("\n⚠️ Keyboard interrupt received during startup")
        shutdown_requested = True
        await cleanup_resources()
    except Exception as e:
        print(f"\n❌ Unexpected error: {e}")
        send_telegram_message(f"❌ <b>MONITORING ERROR</b>\n\nAn unexpected error occurred: {str(e)[:200]}")
        await cleanup_resources()
    finally:
        print("🔚 Application shutdown complete")

def handle_broken_pipe():
    """Handle broken pipe errors gracefully"""
    def exception_handler(loop, context):
        exception = context.get('exception')
        if isinstance(exception, BrokenPipeError):
            # Suppress broken pipe errors
            return
        # Re-raise other exceptions
        loop.default_exception_handler(context)
    
    return exception_handler

# Run the async main function
if __name__ == "__main__":
    try:
        # Set up custom exception handler for broken pipe errors
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.set_exception_handler(handle_broken_pipe())
        
        loop.run_until_complete(main())
    except KeyboardInterrupt:
        print("\n⚠️ Final keyboard interrupt - exiting immediately")
        sys.exit(0)
    except Exception as e:
        # Suppress expected errors during shutdown
        error_msg = str(e).lower()
        if not any(phrase in error_msg for phrase in ["broken pipe", "connection closed", "target closed", "browser has been closed"]):
            print(f"❌ Final error: {e}")
        sys.exit(0)
    finally:
        try:
            loop.close()
        except:
            pass