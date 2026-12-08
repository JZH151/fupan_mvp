package com.jzh151.fupanbox;

import android.app.Activity;
import android.os.Bundle;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

public class MainActivity extends Activity {

    private static final String ENHANCE_JS =
        "(function(){" +
        "function enhance(){" +
        "try{" +
        "var words=['Created by','Hosted with Streamlit'];" +
        "var all=document.querySelectorAll('body *');" +
        "for(var i=0;i<all.length;i++){" +
        "var el=all[i];" +
        "if(el.children.length===0){" +
        "var t=(el.textContent||'').trim();" +
        "for(var j=0;j<words.length;j++){" +
        "if(t.indexOf(words[j])>=0){" +
        "var p=el;" +
        "for(var k=0;k<6&&p;p=p.parentElement,k++){" +
        "p.style.setProperty('display','none','important');" +
        "}" +
        "break;" +
        "}}}}}}catch(e){}" +
        "try{" +
        "var hs=document.querySelectorAll('header,[role=banner]');" +
        "for(var h=0;h<hs.length;h++){" +
        "var t=hs[h].textContent||'';" +
        "if(t.indexOf('Fork')>=0||t.indexOf('Share')>=0){" +
        "hs[h].style.setProperty('display','none','important');" +
        "}}}" +
        "catch(e){}" +
        "}" +
        "enhance();setTimeout(enhance,1200);setTimeout(enhance,3500);" +
        "})();";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        WebView webView = new WebView(this);
        setContentView(webView);

        WebSettings s = webView.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setUseWideViewPort(true);
        s.setLoadWithOverviewMode(true);
        s.setUserAgentString(
            "Mozilla/5.0 (Linux; Android 12; Pixel 5) AppleWebKit/537.36 " +
            "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
        );

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageFinished(WebView view, String url) {
                view.evaluateJavascript(ENHANCE_JS, null);
            }
        });
        webView.loadUrl("https://fupan-box.streamlit.app/");
    }
}
