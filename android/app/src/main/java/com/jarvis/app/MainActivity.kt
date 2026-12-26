package com.jarvis.app

import android.annotation.SuppressLint
import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.speech.RecognizerIntent
import android.view.View
import android.view.WindowInsets
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.EditText
import android.widget.TextView
import android.widget.Toast
import org.json.JSONObject

/** The computer's address as somebody types it: "192.168.1.5" or "http://192.168.1.5:47822/". Null when it is not one of a home network. */
fun home(typed: String): String? {
    val found = Regex("""(?:http://)?(\d{1,3}(?:\.\d{1,3}){3})(?::(\d{1,5}))?/?""").matchEntire(typed.trim().lowercase()) ?: return null
    val ip = found.groupValues[1].split(".").map { it.toInt() }
    val port = found.groupValues[2].ifEmpty { "47822" }.toInt()
    val private = ip[0] == 10 || ip[0] == 172 && ip[1] in 16..31 || ip[0] == 192 && ip[1] == 168
    return if (private && ip.all { it <= 255 } && port in 1..65535) "${ip.joinToString(".")}:$port" else null
}

/** The phone page of the Jarvis on the computer (src/jarvis/phone.py), as an app. Pairing, the cookie and what a phone may do are all
 *  decided there. Here: which computer, and speech recognition, which a browser only offers to encrypted pages. */
class MainActivity : Activity() {
    private lateinit var web: WebView
    private lateinit var ask: View
    private lateinit var address: EditText
    private lateinit var problem: TextView
    private var computer = ""

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        setContentView(R.layout.main)
        web = findViewById(R.id.web)
        ask = findViewById(R.id.ask)
        address = findViewById(R.id.address)
        problem = findViewById(R.id.problem)
        if (Build.VERSION.SDK_INT >= 30) findViewById<View>(R.id.root).setOnApplyWindowInsetsListener { v, insets ->
            val i = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout() or WindowInsets.Type.ime())
            v.setPadding(i.left, i.top, i.right, i.bottom)
            WindowInsets.CONSUMED
        }
        setUpPage()
        findViewById<View>(R.id.connect).setOnClickListener { connect() }
        address.setOnEditorActionListener { _, key, _ -> (key == EditorInfo.IME_ACTION_GO).also { if (it) connect() } }
        address.setText(getPreferences(MODE_PRIVATE).getString("computer", ""))
        if (address.text.isNotEmpty()) connect()
    }

    @SuppressLint("SetJavaScriptEnabled")  // the page is Jarvis's own, and nothing else can be opened
    private fun setUpPage() {
        web.setBackgroundColor(getColor(R.color.ic_launcher_background))
        web.settings.javaScriptEnabled = true
        web.settings.allowContentAccess = false
        web.addJavascriptInterface(Bridge(), "JarvisApp")
        web.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) =
                request.url.scheme != "http" || request.url.authority != computer

            override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                if (request.isForMainFrame) choose(getString(R.string.unreachable, computer))
            }

            override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, answer: WebResourceResponse) {
                if (request.isForMainFrame) choose(getString(R.string.refused, computer))
            }

            override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
                recreate()  // Android took its memory back; without this the whole app would end
                return true
            }
        }
    }

    private fun connect() {
        val typed = home(address.text.toString())
        if (typed == null) {
            choose(getString(R.string.no_address))
            return
        }
        computer = typed
        getPreferences(MODE_PRIVATE).edit().putString("computer", typed).apply()
        getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(address.windowToken, 0)
        ask.visibility = View.GONE
        web.visibility = View.VISIBLE
        web.loadUrl("http://$typed/")
    }

    private fun choose(why: String = "") {
        problem.text = why
        web.visibility = View.GONE
        ask.visibility = View.VISIBLE
    }

    /** What the page can ask of the phone: these two things and nothing else. */
    private inner class Bridge {
        @JavascriptInterface
        fun talk() = runOnUiThread {
            val listen = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            try {
                @Suppress("DEPRECATION") startActivityForResult(listen, 1)
            } catch (_: ActivityNotFoundException) {
                Toast.makeText(this@MainActivity, R.string.no_speech, Toast.LENGTH_LONG).show()
            }
        }

        @JavascriptInterface
        fun another() = runOnUiThread { choose() }
    }

    @Deprecated("the replacement needs a library")
    override fun onActivityResult(request: Int, result: Int, data: Intent?) {
        val heard = data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)?.firstOrNull() ?: return
        if (result == RESULT_OK) web.evaluateJavascript("document.getElementById('ask-text').value = ${JSONObject.quote(heard)}", null)
    }

    override fun onPause() {
        web.onPause()
        CookieManager.getInstance().flush()  // else a pairing is only on disk half a minute later
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        web.onResume()
    }

    override fun onDestroy() {
        web.destroy()
        super.onDestroy()
    }
}
