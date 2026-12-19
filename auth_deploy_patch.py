from pathlib import Path
import re
p=Path('app_real.py'); s=p.read_text()
anchor='@app.post("/api/auth/login")\nasync def auth_login(payload: LoginReq):'
assert anchor in s, 'login API anchor missing'
endpoints='''@app.post("/api/auth/login-code")
async def auth_login_code(payload: EmailReq):
    email=(payload.email or "").strip().lower()
    if not EMAIL_RE.match(email): return JSONResponse({"ok":False,"message":"Enter a valid email address."},status_code=400)
    status,data=await asyncio.get_event_loop().run_in_executor(None,lambda:sb_request("POST","/auth/v1/otp",{"email":email,"create_user":False}))
    if status not in (200,201): return JSONResponse({"ok":False,"message":str(data.get("msg") or data.get("message") or "Could not send sign-in code.")[:180]},status_code=400)
    return JSONResponse({"ok":True})

@app.post("/api/auth/login-verify")
async def auth_login_verify(payload: VerifyReq):
    email=(payload.email or "").strip().lower(); code=(payload.code or "").strip()
    if not EMAIL_RE.match(email) or not code: return JSONResponse({"ok":False,"message":"Enter your email and verification code."},status_code=400)
    status,data=await asyncio.get_event_loop().run_in_executor(None,lambda:sb_request("POST","/auth/v1/verify",{"type":"email","email":email,"token":code}))
    if status!=200 or not data.get("access_token"):
        status,data=await asyncio.get_event_loop().run_in_executor(None,lambda:sb_request("POST","/auth/v1/verify",{"type":"magiclink","email":email,"token":code}))
    if status!=200 or not data.get("access_token"): return JSONResponse({"ok":False,"message":str(data.get("msg") or data.get("message") or "Invalid or expired code.")[:180]},status_code=400)
    user=data.get("user") or {}; uid=user.get("id")
    prof=await asyncio.get_event_loop().run_in_executor(None,_profile_get,uid) if uid else None
    resp=JSONResponse({"ok":True,"username":(prof or {}).get("username") or ((user.get("user_metadata") or {}).get("username"))})
    return _set_auth_cookies(resp,data)

'''
if '@app.post("/api/auth/login-code")' not in s: s=s.replace(anchor,endpoints+anchor,1)
compile(s,str(p),'exec'); p.write_text(s)

p=Path('templates/login.html'); s=p.read_text()
s,n=re.subn(r'<form id="login_form" class="auth-form" autocomplete="on">.*?</form>', '''<form id="login_form" class="auth-form" autocomplete="on">
        <input id="login_identifier" class="auth-input" type="email" placeholder="Email address" autocomplete="email" required>
        <div id="login_code_wrap" style="display:none"><input id="login_code" class="auth-input code-input" type="text" inputmode="numeric" autocomplete="one-time-code" placeholder="Email verification code" maxlength="12"></div>
        <button id="login_btn" class="auth-btn" type="submit">Send sign-in code</button><div id="login_error" class="auth-error"></div><div id="login_info" class="auth-info"></div>
      </form>''',s,count=1,flags=re.S)
assert n==1, 'login form anchor missing'; p.write_text(s)

p=Path('static/js/auth.js'); s=p.read_text(); a=s.find('  // ---------- LOGIN ----------')
if a<0: a=s.index('  // ---------- PASSWORDLESS LOGIN ----------')
b=s.index('  // ---------- SIGNUP ----------',a)
login='''  // ---------- PASSWORDLESS LOGIN ----------
  if ($("login_form")) {
    let codeSent=false;
    $("login_form").addEventListener("submit",async e=>{
      e.preventDefault(); const err=$("login_error"),btn=$("login_btn"); showErr(err,"");
      if(!codeSent){btnLoading(btn,true,"Sending code...");const r=await api("/api/auth/login-code",{email:$("login_identifier").value.trim()});btnLoading(btn,false);if(!r.ok)return showErr(err,r.data.message||"Could not send sign-in code.");codeSent=true;$("login_code_wrap").style.display="block";$("login_identifier").readOnly=true;btn.textContent="Verify & Log In";if($("login_info"))$("login_info").textContent="Code sent. Enter it to continue.";$("login_code").focus();return;}
      btnLoading(btn,true,"Verifying...");const r=await api("/api/auth/login-verify",{email:$("login_identifier").value.trim(),code:$("login_code").value.trim()});btnLoading(btn,false);if(!r.ok)return showErr(err,r.data.message||"Invalid or expired code.");try{localStorage.setItem("gn_account_hint",JSON.stringify({username:r.data.username||"profile"}));}catch(e){}location.replace(new URLSearchParams(location.search).get("next")||"/");
    });
  }

'''
s=s[:a]+login+s[b:]
s,n=s.replace('''      if (r.data.needs_password) {
        location.href = "/setup";
      } else {
        location.href = "/";
      }''','''      try { localStorage.setItem("gn_account_hint", JSON.stringify({username:r.data.username || sessionStorage.getItem("gn_signup_username") || "profile"})); } catch(e) {}
      location.replace("/");''',1),1
assert n==1 or 'location.replace("/")' in s,'signup verification redirect anchor missing'; p.write_text(s)

p=Path('static/js/main.js'); s=p.read_text()
anchor='  window.GN_USER = null;\n  (async () => {'
replacement='''  window.GN_USER = null;
  const hint=(()=>{try{return JSON.parse(localStorage.getItem("gn_account_hint")||"null")}catch(e){return null}})();
  const loginHint=document.getElementById("btn_login"), signupHint=document.getElementById("btn_signup"), chipHint=document.getElementById("user_chip");
  if(hint&&chipHint){if(loginHint)loginHint.style.display="none";if(signupHint)signupHint.style.display="none";chipHint.style.display="flex";const n=document.getElementById("user_chip_name"),av=document.getElementById("user_chip_avatar");if(n)n.textContent="@"+(hint.username||"profile");if(av){av.textContent=(hint.username||"G").charAt(0).toUpperCase();av.style.background=hint.avatar_color||"#00a859";}}
  (async () => {'''
assert anchor in s,'main auth startup anchor missing'; s=s.replace(anchor,replacement,1)
anchor='''        window.GN_USER = d.user || null;
        const login = document.getElementById("btn_login");'''
replacement='''        window.GN_USER = d.user || null;
        if(window.GN_USER)try{localStorage.setItem("gn_account_hint",JSON.stringify({username:window.GN_USER.username,avatar_color:window.GN_USER.avatar_color}));}catch(e){}
        const login = document.getElementById("btn_login");'''
assert anchor in s,'main auth success anchor missing'; s=s.replace(anchor,replacement,1)
anchor='''      }
    } catch (e) {}
  })();

  // 1. Clear button'''
replacement='''      } else { try{localStorage.removeItem("gn_account_hint");}catch(e){} }
    } catch (e) {}
  })();

  // 1. Clear button'''
assert anchor in s,'main auth unauth anchor missing'; s=s.replace(anchor,replacement,1)
p.write_text(s)
print('Passwordless auth patch applied')
