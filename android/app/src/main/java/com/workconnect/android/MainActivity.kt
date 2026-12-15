package com.workconnect.android

import android.annotation.SuppressLint
import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import android.os.Bundle
import android.view.View
import android.webkit.CookieManager
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.WindowCompat

class MainActivity : AppCompatActivity() {
    private lateinit var webView: WebView
    private lateinit var errorPanel: LinearLayout
    private lateinit var errorMessage: TextView
    private lateinit var progressBar: ProgressBar
    private var pendingFileSelection: ValueCallback<Array<Uri>>? = null

    private val filePickerLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        val callback = pendingFileSelection ?: return@registerForActivityResult
        pendingFileSelection = null
        try {
            val selectedFiles = if (result.resultCode == RESULT_OK && result.data != null) {
                WebChromeClient.FileChooserParams.parseResult(
                    result.resultCode,
                    result.data
                )
            } else {
                null
            }
            callback.onReceiveValue(selectedFiles)
        } catch (_: Exception) {
            callback.onReceiveValue(null)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        WindowCompat.setDecorFitsSystemWindows(window, true)

        try {
            setContentView(R.layout.activity_main)

            webView = findViewById(R.id.workconnect_webview)
            errorPanel = findViewById(R.id.error_panel)
            errorMessage = findViewById(R.id.error_message)
            progressBar = findViewById(R.id.page_progress)

            findViewById<Button>(R.id.retry_button).setOnClickListener {
                errorPanel.visibility = View.GONE
                if (::webView.isInitialized) {
                    webView.visibility = View.VISIBLE
                    val currentUrl = webView.url
                    if (currentUrl.isNullOrBlank()) {
                        webView.loadUrl(HOME_URL)
                    } else {
                        webView.reload()
                    }
                }
            }

            configureWebView()

            onBackPressedDispatcher.addCallback(
                this,
                object : OnBackPressedCallback(true) {
                    override fun handleOnBackPressed() {
                        if (::webView.isInitialized && webView.canGoBack()) {
                            webView.goBack()
                        } else {
                            finish()
                        }
                    }
                }
            )

            var restored = false
            if (savedInstanceState != null && ::webView.isInitialized) {
                try {
                    restored = webView.restoreState(savedInstanceState) != null
                } catch (_: Exception) {
                    restored = false
                }
            }
            if (!restored && ::webView.isInitialized) {
                webView.loadUrl(HOME_URL)
            }
        } catch (_: Exception) {
            // Safe fallback if layout inflation or WebView creation fails on device
            try {
                showLoadError(getString(R.string.page_load_error))
            } catch (_: Exception) {
                // Ignore fallback exceptions
            }
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun configureWebView() {
        if (!::webView.isInitialized) return

        try {
            CookieManager.getInstance().apply {
                setAcceptCookie(true)
                setAcceptThirdPartyCookies(webView, true)
            }
        } catch (_: Exception) {
            // Ignore cookie manager failure on non-standard webview builds
        }

        webView.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = true
            javaScriptCanOpenWindowsAutomatically = false
            setSupportMultipleWindows(false)
            databaseEnabled = true
            useWideViewPort = true
            loadWithOverviewMode = true
            mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
        }

        webView.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(
                view: WebView,
                request: WebResourceRequest
            ): Boolean = handleNavigation(request.url)

            @Suppress("DEPRECATION")
            override fun shouldOverrideUrlLoading(view: WebView, url: String): Boolean =
                handleNavigation(Uri.parse(url))

            override fun onPageStarted(view: WebView, url: String, favicon: Bitmap?) {
                if (::errorPanel.isInitialized) errorPanel.visibility = View.GONE
                if (::webView.isInitialized) webView.visibility = View.VISIBLE
                if (::progressBar.isInitialized) {
                    progressBar.progress = 0
                    progressBar.visibility = View.VISIBLE
                }
            }

            override fun onPageFinished(view: WebView, url: String) {
                if (::progressBar.isInitialized) progressBar.visibility = View.GONE
            }

            override fun onReceivedError(
                view: WebView,
                request: WebResourceRequest,
                error: WebResourceError
            ) {
                if (request.isForMainFrame) {
                    showLoadError(getString(R.string.page_load_error))
                }
            }

            override fun onReceivedHttpError(
                view: WebView,
                request: WebResourceRequest,
                errorResponse: WebResourceResponse
            ) {
                if (request.isForMainFrame && errorResponse.statusCode >= 400) {
                    showLoadError(
                        getString(R.string.http_error, errorResponse.statusCode)
                    )
                }
            }
        }

        webView.webChromeClient = object : WebChromeClient() {
            override fun onProgressChanged(view: WebView, newProgress: Int) {
                if (::progressBar.isInitialized) {
                    progressBar.progress = newProgress
                    if (newProgress >= 100) {
                        progressBar.visibility = View.GONE
                    }
                }
            }

            override fun onShowFileChooser(
                view: WebView,
                filePathCallback: ValueCallback<Array<Uri>>,
                fileChooserParams: FileChooserParams
            ): Boolean {
                pendingFileSelection?.onReceiveValue(null)
                pendingFileSelection = filePathCallback
                return try {
                    val intent = fileChooserParams.createIntent()
                    val chooser = Intent.createChooser(
                        intent,
                        getString(R.string.choose_file)
                    )
                    filePickerLauncher.launch(chooser)
                    true
                } catch (_: Exception) {
                    pendingFileSelection = null
                    filePathCallback.onReceiveValue(null)
                    Toast.makeText(
                        this@MainActivity,
                        R.string.file_picker_unavailable,
                        Toast.LENGTH_LONG
                    ).show()
                    true
                }
            }
        }
    }

    private fun handleNavigation(uri: Uri?): Boolean {
        if (uri == null) return false
        val scheme = uri.scheme?.lowercase()
        val host = uri.host

        if (scheme == "https" && WORKCONNECT_HOST.equals(host, ignoreCase = true)) {
            return false
        }
        if (scheme == "http" && WORKCONNECT_HOST.equals(host, ignoreCase = true)) {
            if (::webView.isInitialized) {
                webView.loadUrl(uri.buildUpon().scheme("https").build().toString())
            }
            return true
        }

        if (scheme == "http" || scheme == "https" ||
            scheme == "mailto" || scheme == "tel" || scheme == "sms" || scheme == "geo"
        ) {
            return try {
                startActivity(Intent(Intent.ACTION_VIEW, uri))
                true
            } catch (_: Exception) {
                Toast.makeText(
                    this,
                    R.string.external_link_unavailable,
                    Toast.LENGTH_LONG
                ).show()
                true
            }
        }

        return true
    }

    private fun showLoadError(message: String) {
        if (::progressBar.isInitialized) progressBar.visibility = View.GONE
        if (::webView.isInitialized) webView.visibility = View.GONE
        if (::errorMessage.isInitialized) errorMessage.text = message
        if (::errorPanel.isInitialized) errorPanel.visibility = View.VISIBLE
    }

    override fun onSaveInstanceState(outState: Bundle) {
        if (::webView.isInitialized) {
            try {
                webView.saveState(outState)
            } catch (_: Exception) {
                // Ignore saveState failure
            }
        }
        super.onSaveInstanceState(outState)
    }

    override fun onPause() {
        if (::webView.isInitialized) {
            try {
                webView.onPause()
            } catch (_: Exception) {
                // Ignore onPause failure
            }
        }
        try {
            CookieManager.getInstance().flush()
        } catch (_: Exception) {
            // Ignore flush failure
        }
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        if (::webView.isInitialized) {
            try {
                webView.onResume()
            } catch (_: Exception) {
                // Ignore onResume failure
            }
        }
    }

    override fun onDestroy() {
        pendingFileSelection?.onReceiveValue(null)
        pendingFileSelection = null
        if (::webView.isInitialized) {
            try {
                webView.destroy()
            } catch (_: Exception) {
                // Ignore destroy failure
            }
        }
        super.onDestroy()
    }

    companion object {
        private const val WORKCONNECT_HOST = "workconnect-opal.vercel.app"
        private const val HOME_URL = "https://workconnect-opal.vercel.app/"
    }
}