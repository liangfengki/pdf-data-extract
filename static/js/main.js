(function () {
    "use strict";

    var COLORS = ["#4f6ef7", "#f59e0b", "#10b981", "#ef4444", "#8b5cf6", "#06b6d4", "#f97316", "#6366f1", "#14b8a6", "#e11d48"];
    var charts = {};
    var currentFilters = {};
    var selectedShops = {};
    var allRecords = [];
    var tablePage = 1;
    var tableSort = { field: "source_date", asc: true };
    var tableSearchText = "";
    var shopBarMode = "group";
    var activePreset = "all";
    var allDates = [];
    var selectedDates = {};
    var issuesData = [];
    var issuesPage = 1;
    var uploadEntries = [];
    var CATEGORIES_LIST = ["CK", "HU", "KE", "MO", "YO"];
    window.__currentUsername = document.querySelector(".nav-user") ? document.querySelector(".nav-user").textContent : "";

    function init() {
        initTabs();
        bindEvents();
        loadCategories().then(function() {
            loadSummary();
        });
    }

    function loadCategories() {
        return fetch("/api/categories")
            .then(function (r) { return r.json(); })
            .then(function (data) {
                if (data.categories && data.categories.length > 0) {
                    CATEGORIES_LIST = data.categories;
                }
                return CATEGORIES_LIST;
            })
            .catch(function () {
                // Keep default categories if fetch fails
                return CATEGORIES_LIST;
            });
    }

    function initTabs() {
        document.querySelectorAll(".nav-tab").forEach(function (tab) {
            tab.addEventListener("click", function (e) {
                e.preventDefault();
                var target = this.getAttribute("data-tab");
                document.querySelectorAll(".nav-tab").forEach(function (t) { t.classList.remove("active"); });
                this.classList.add("active");
                document.querySelectorAll(".tab-panel").forEach(function (p) { p.classList.remove("active"); });
                document.getElementById("tab-" + target).classList.add("active");
                setTimeout(resizeAllCharts, 50);
                if (target === "shop") loadShopAnalysis();
                if (target === "issues") loadIssues();
            });
        });
    }

    function bindEvents() {
        document.getElementById("btn-upload-toggle").addEventListener("click", function () {
            document.getElementById("upload-modal-overlay").classList.remove("hidden");
        });

        document.getElementById("btn-upload-close").addEventListener("click", closeUploadModal);
        document.getElementById("btn-upload-cancel").addEventListener("click", closeUploadModal);
        document.getElementById("upload-modal-overlay").addEventListener("click", function (e) {
            if (e.target === this) closeUploadModal();
        });

        var dropzone = document.getElementById("upload-dropzone");
        dropzone.addEventListener("dragover", function (e) {
            e.preventDefault();
            this.classList.add("dragover");
        });
        dropzone.addEventListener("dragleave", function () {
            this.classList.remove("dragover");
        });
        dropzone.addEventListener("drop", function (e) {
            e.preventDefault();
            this.classList.remove("dragover");
            var items = e.dataTransfer.items;
            if (items && items.length > 0 && items[0].webkitGetAsEntry) {
                collectDroppedEntries(items, function (files) {
                    addFiles(files);
                });
            } else {
                addFiles(e.dataTransfer.files);
            }
        });

        document.getElementById("btn-select-files").addEventListener("click", function (e) {
            e.stopPropagation();
            document.getElementById("upload-file-input").click();
        });

        document.getElementById("btn-select-folder").addEventListener("click", function (e) {
            e.stopPropagation();
            document.getElementById("upload-folder-input").click();
        });

        document.getElementById("upload-file-input").addEventListener("change", function () {
            addFiles(this.files);
            this.value = "";
        });

        document.getElementById("upload-folder-input").addEventListener("change", function () {
            addFiles(this.files);
            this.value = "";
        });

        document.getElementById("btn-upload-submit").addEventListener("click", uploadFilesAction);

        document.getElementById("btn-download").addEventListener("click", function () {
            window.location.href = "/download/excel?category=ALL";
        });

        document.getElementById("btn-reset-filter").addEventListener("click", function () {
            resetFilters();
            refresh();
        });

        document.getElementById("filter-date-from").addEventListener("change", function () {
            collectFilters();
            refresh();
        });

        document.getElementById("filter-date-to").addEventListener("change", function () {
            collectFilters();
            refresh();
        });

        document.querySelectorAll(".preset-btn").forEach(function (btn) {
            btn.addEventListener("click", function (e) {
                var preset = this.getAttribute("data-preset");
                setActivePreset(preset);
                if (preset !== "pick") {
                    collectFilters();
                    refresh();
                }
            });
        });

        var datePickWrap = document.querySelector(".date-pick-wrap");
        if (datePickWrap) {
            datePickWrap.addEventListener("click", function (e) {
                e.stopPropagation();
            });
        }

        document.getElementById("table-search").addEventListener("input", function (e) {
            tableSearchText = e.target.value.toLowerCase();
            tablePage = 1;
            renderTable();
        });

        document.getElementById("btn-export-csv").addEventListener("click", exportCSV);
        document.getElementById("btn-export-issues").addEventListener("click", exportIssuesCSV);

        document.querySelectorAll("#data-table th[data-sort]").forEach(function (th) {
            th.addEventListener("click", function () {
                var field = this.getAttribute("data-sort");
                if (tableSort.field === field) {
                    tableSort.asc = !tableSort.asc;
                } else {
                    tableSort.field = field;
                    tableSort.asc = true;
                }
                renderTable();
            });
        });

        document.querySelectorAll(".toggle-btn").forEach(function (btn) {
            btn.addEventListener("click", function () {
                document.querySelectorAll(".toggle-btn").forEach(function (b) { b.classList.remove("active"); });
                this.classList.add("active");
                shopBarMode = this.getAttribute("data-mode");
                if (window._shopData) renderShopBarChart(window._shopData);
            });
        });

        window.addEventListener("resize", resizeAllCharts);

        document.addEventListener("click", function (e) {
            var wrap = document.querySelector(".date-pick-wrap");
            var dropdown = document.getElementById("date-dropdown");
            if (wrap && dropdown && !wrap.contains(e.target)) {
                dropdown.classList.add("hidden");
            }
        });

        var btnPwd = document.getElementById("btn-change-pwd");
        if (btnPwd) {
            btnPwd.addEventListener("click", function () {
                document.getElementById("setting-username").value = window.__currentUsername || document.querySelector(".nav-user").textContent;
                document.getElementById("pwd-current").value = "";
                document.getElementById("pwd-new").value = "";
                document.getElementById("pwd-confirm").value = "";
                var errEl = document.getElementById("pwd-error");
                if (errEl) errEl.classList.add("hidden");
                var succEl = document.getElementById("pwd-success");
                if (succEl) succEl.classList.add("hidden");
                document.getElementById("pwd-modal-overlay").classList.remove("hidden");
            });
        }

        var btnPwdClose = document.getElementById("btn-pwd-close");
        if (btnPwdClose) {
            btnPwdClose.addEventListener("click", function () {
                document.getElementById("pwd-modal-overlay").classList.add("hidden");
            });
        }

        var btnPwdCancel = document.getElementById("btn-pwd-cancel");
        if (btnPwdCancel) {
            btnPwdCancel.addEventListener("click", function () {
                document.getElementById("pwd-modal-overlay").classList.add("hidden");
            });
        }

        var pwdOverlay = document.getElementById("pwd-modal-overlay");
        if (pwdOverlay) {
            pwdOverlay.addEventListener("click", function (e) {
                if (e.target === this) this.classList.add("hidden");
            });
        }

        var btnPwdSubmit = document.getElementById("btn-pwd-submit");
        if (btnPwdSubmit) {
            btnPwdSubmit.addEventListener("click", function () {
                var newUsername = document.getElementById("setting-username").value.trim();
                var current = document.getElementById("pwd-current").value;
                var newPw = document.getElementById("pwd-new").value;
                var confirmPw = document.getElementById("pwd-confirm").value;
                var errEl = document.getElementById("pwd-error");
                var succEl = document.getElementById("pwd-success");
                if (errEl) errEl.classList.add("hidden");
                if (succEl) succEl.classList.add("hidden");

                var originalUsername = window.__currentUsername || document.querySelector(".nav-user").textContent;
                var usernameChanged = newUsername !== originalUsername;
                var passwordChanged = !!newPw;

                if (!usernameChanged && !passwordChanged) {
                    if (errEl) { errEl.textContent = "未做任何修改"; errEl.classList.remove("hidden"); }
                    return;
                }
                if (usernameChanged && !current) {
                    if (errEl) { errEl.textContent = "修改用户名需要输入当前密码"; errEl.classList.remove("hidden"); }
                    return;
                }
                if (passwordChanged) {
                    if (!current) {
                        if (errEl) { errEl.textContent = "修改密码需要输入当前密码"; errEl.classList.remove("hidden"); }
                        return;
                    }
                    if (newPw !== confirmPw) {
                        if (errEl) { errEl.textContent = "两次输入的新密码不一致"; errEl.classList.remove("hidden"); }
                        return;
                    }
                    if (newPw.length < 6) {
                        if (errEl) { errEl.textContent = "新密码至少6位"; errEl.classList.remove("hidden"); }
                        return;
                    }
                }

                var tasks = [];

                if (usernameChanged) {
                    tasks.push(fetch("/api/change-username", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ new_username: newUsername, password: current }),
                    }).then(function (r) { return r.json(); }));
                }

                if (passwordChanged) {
                    tasks.push(fetch("/api/change-password", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ current_password: current, new_password: newPw, confirm_password: confirmPw }),
                    }).then(function (r) { return r.json(); }));
                }

                Promise.all(tasks).then(function (results) {
                    var errors = results.filter(function (d) { return d.error; });
                    if (errors.length) {
                        if (errEl) { errEl.textContent = errors[0].error; errEl.classList.remove("hidden"); }
                    } else {
                        var msgs = [];
                        if (usernameChanged) msgs.push("用户名");
                        if (passwordChanged) msgs.push("密码");
                        if (succEl) { succEl.textContent = msgs.join("和") + "修改成功"; succEl.classList.remove("hidden"); }
                        if (usernameChanged) {
                            window.__currentUsername = newUsername;
                            var navUser = document.querySelector(".nav-user");
                            if (navUser) navUser.textContent = newUsername;
                        }
                        document.getElementById("pwd-current").value = "";
                        document.getElementById("pwd-new").value = "";
                        document.getElementById("pwd-confirm").value = "";
                        setTimeout(function () {
                            document.getElementById("pwd-modal-overlay").classList.add("hidden");
                        }, 1500);
                    }
                }).catch(function () {
                    if (errEl) { errEl.textContent = "请求失败，请重试"; errEl.classList.remove("hidden"); }
                });
            });
        }

        // Data management modal
        var btnDataMgmt = document.getElementById("btn-data-mgmt");
        if (btnDataMgmt) {
            btnDataMgmt.addEventListener("click", function () {
                document.getElementById("data-modal-overlay").classList.remove("hidden");
                loadUploadsList();
            });
        }

        var btnDataClose = document.getElementById("btn-data-close");
        if (btnDataClose) {
            btnDataClose.addEventListener("click", function () {
                document.getElementById("data-modal-overlay").classList.add("hidden");
            });
        }

        document.getElementById("data-modal-overlay").addEventListener("click", function (e) {
            if (e.target === this) this.classList.add("hidden");
        });

        document.querySelectorAll(".data-tab-btn").forEach(function (btn) {
            btn.addEventListener("click", function () {
                var target = this.getAttribute("data-dtab");
                document.querySelectorAll(".data-tab-btn").forEach(function (b) { b.classList.remove("active"); });
                this.classList.add("active");
                document.querySelectorAll(".data-tab-panel").forEach(function (p) { p.classList.remove("active"); });
                document.getElementById("dtab-" + target).classList.add("active");
                if (target === "uploads") loadUploadsList();
                if (target === "dates") loadDatesList();
            });
        });

        var btnClearAll = document.getElementById("btn-clear-all");
        if (btnClearAll) {
            btnClearAll.addEventListener("click", function () {
                showConfirm("确认清除所有数据", "此操作将删除所有上传的 PDF 文件和提取的数据，不可恢复。确定要继续吗？", function () {
                    fetch("/api/data/all", { method: "DELETE" })
                        .then(function (r) { return r.json(); })
                        .then(function (data) {
                            if (data.success) {
                                loadUploadsList();
                                loadDatesList();
                                refresh();
                            }
                        });
                });
            });
        }

        var btnConfirmClose = document.getElementById("btn-confirm-close");
        if (btnConfirmClose) {
            btnConfirmClose.addEventListener("click", function () {
                document.getElementById("confirm-modal-overlay").classList.add("hidden");
            });
        }

        var btnConfirmCancel = document.getElementById("btn-confirm-cancel");
        if (btnConfirmCancel) {
            btnConfirmCancel.addEventListener("click", function () {
                document.getElementById("confirm-modal-overlay").classList.add("hidden");
            });
        }

        document.getElementById("confirm-modal-overlay").addEventListener("click", function (e) {
            if (e.target === this) this.classList.add("hidden");
        });

        // AI Analysis - topic tab switching
        document.querySelectorAll(".ai-topic-tab").forEach(function (tab) {
            tab.addEventListener("click", function () {
                var topic = this.getAttribute("data-topic");
                switchAITab(topic);
            });
        });

        // AI Analysis - generate/regenerate buttons (event delegation)
        document.getElementById("tab-ai").addEventListener("click", function (e) {
            var btn = e.target.closest(".ai-gen-btn, .ai-regen-btn");
            if (btn) {
                var topic = btn.getAttribute("data-topic");
                startAIAnalysis(topic);
            }
            var stopBtn = e.target.closest(".ai-stop-btn");
            if (stopBtn) {
                var topic = stopBtn.getAttribute("data-topic");
                stopAIAnalysis(topic);
            }
        });

        // AI Analysis - custom question
        var btnAiAsk = document.getElementById("btn-ai-ask");
        if (btnAiAsk) {
            btnAiAsk.addEventListener("click", function () {
                var q = document.getElementById("ai-question").value.trim();
                if (q) startAICustomAnalysis(q);
            });
        }
        var aiQuestionInput = document.getElementById("ai-question");
        if (aiQuestionInput) {
            aiQuestionInput.addEventListener("keydown", function (e) {
                if (e.key === "Enter") {
                    var q = this.value.trim();
                    if (q) startAICustomAnalysis(q);
                }
            });
        }
        var btnCustomClose = document.getElementById("btn-ai-custom-close");
        if (btnCustomClose) {
            btnCustomClose.addEventListener("click", function () {
                document.getElementById("ai-custom-result").classList.add("hidden");
            });
        }
    }

    function showConfirm(title, message, onConfirm) {
        document.getElementById("confirm-title").textContent = title;
        document.getElementById("confirm-message").textContent = message;
        var overlay = document.getElementById("confirm-modal-overlay");
        overlay.classList.remove("hidden");
        var btnOk = document.getElementById("btn-confirm-ok");
        var newBtn = btnOk.cloneNode(true);
        btnOk.parentNode.replaceChild(newBtn, btnOk);
        newBtn.addEventListener("click", function () {
            overlay.classList.add("hidden");
            onConfirm();
        });
    }

    function loadUploadsList() {
        fetch("/api/uploads")
            .then(function (r) { return r.json(); })
            .then(function (data) {
                var container = document.getElementById("uploads-list");
                if (!data.uploads || data.uploads.length === 0) {
                    container.innerHTML = '<p class="empty-hint">暂无已提取的数据</p>';
                    return;
                }
                var html = '<table class="data-table"><thead><tr>';
                html += '<th>日期</th><th>店铺</th><th>文件名</th><th>大小</th><th>操作</th>';
                html += '</tr></thead><tbody>';
                data.uploads.forEach(function (u) {
                    var sizeKB = (u.size / 1024).toFixed(1) + " KB";
                    html += '<tr>';
                    html += '<td>' + esc(u.date) + '</td>';
                    html += '<td>' + esc(u.category) + '</td>';
                    html += '<td>' + esc(u.filename) + '</td>';
                    html += '<td>' + sizeKB + '</td>';
                    html += '<td><button class="btn btn-danger-sm btn-delete-upload" data-filename="' + esc(u.filename) + '">删除</button></td>';
                    html += '</tr>';
                });
                html += '</tbody></table>';
                container.innerHTML = html;

                container.querySelectorAll(".btn-delete-upload").forEach(function (btn) {
                    btn.addEventListener("click", function () {
                        var fname = this.getAttribute("data-filename");
                        showConfirm("确认删除", "确定要删除 " + fname + " 吗？", function () {
                            fetch("/api/data/uploads/" + encodeURIComponent(fname), { method: "DELETE" })
                                .then(function (r) { return r.json(); })
                                .then(function (data) {
                                    if (data.success) {
                                        loadUploadsList();
                                        loadDatesList();
                                        refresh();
                                    }
                                });
                        });
                    });
                });
            });
    }

    function loadDatesList() {
        fetch("/api/uploads")
            .then(function (r) { return r.json(); })
            .then(function (data) {
                var container = document.getElementById("dates-list");
                var dateMap = {};
                if (data.uploads) {
                    data.uploads.forEach(function (u) {
                        if (!u.date) return;
                        if (!dateMap[u.date]) dateMap[u.date] = { categories: new Set(), count: 0 };
                        dateMap[u.date].categories.add(u.category);
                        dateMap[u.date].count++;
                    });
                }
                var dates = Object.keys(dateMap).sort(function(a, b) { return _dateToNum(a) - _dateToNum(b); });
                if (dates.length === 0) {
                    container.innerHTML = '<p class="empty-hint">暂无数据</p>';
                    return;
                }
                var html = '<table class="data-table"><thead><tr>';
                html += '<th>日期</th><th>店铺分类</th><th>文件数</th><th>操作</th>';
                html += '</tr></thead><tbody>';
                dates.forEach(function (d) {
                    var cats = Array.from(dateMap[d].categories).join(", ");
                    html += '<tr>';
                    html += '<td>' + esc(d) + '</td>';
                    html += '<td>' + esc(cats) + '</td>';
                    html += '<td>' + dateMap[d].count + '</td>';
                    html += '<td><button class="btn btn-danger-sm btn-delete-date" data-date="' + esc(d) + '">删除</button></td>';
                    html += '</tr>';
                });
                html += '</tbody></table>';
                container.innerHTML = html;

                container.querySelectorAll(".btn-delete-date").forEach(function (btn) {
                    btn.addEventListener("click", function () {
                        var date = this.getAttribute("data-date");
                        showConfirm("确认删除", "确定要删除日期 " + date + " 的所有数据吗？", function () {
                            fetch("/api/data/by-date", {
                                method: "DELETE",
                                headers: { "Content-Type": "application/json" },
                                body: JSON.stringify({ date: date }),
                            })
                            .then(function (r) { return r.json(); })
                            .then(function (data) {
                                if (data.success) {
                                    loadUploadsList();
                                    loadDatesList();
                                    refresh();
                                }
                            });
                        });
                    });
                });
            });
    }

    function closeUploadModal() {
        document.getElementById("upload-modal-overlay").classList.add("hidden");
        uploadEntries = [];
        renderFileList();
        var hintEl = document.getElementById("detect-status");
        if (hintEl) { hintEl.textContent = ""; hintEl.className = "detect-status"; }
        document.getElementById("upload-results").classList.add("hidden");
        document.getElementById("upload-progress").classList.add("hidden");
        document.getElementById("btn-upload-submit").disabled = true;
        document.getElementById("btn-upload-submit").textContent = "开始提取";
    }

    function collectDroppedEntries(items, callback) {
        var pdfFiles = [];
        var pending = 0;

        function processEntry(entry, parentPath) {
            var currentPath = parentPath ? parentPath + "/" + entry.name : entry.name;
            if (entry.isFile) {
                pending++;
                entry.file(function (file) {
                    if (file.name.toLowerCase().endsWith(".pdf")) {
                        file._relativePath = currentPath;
                        pdfFiles.push(file);
                    }
                    pending--;
                    if (pending === 0) callback(pdfFiles);
                }, function () {
                    pending--;
                    if (pending === 0) callback(pdfFiles);
                });
            } else if (entry.isDirectory) {
                pending++;
                var reader = entry.createReader();
                var allSubEntries = [];
                function readBatch() {
                    reader.readEntries(function (batch) {
                        if (batch.length === 0) {
                            pending--;
                            for (var j = 0; j < allSubEntries.length; j++) {
                                processEntry(allSubEntries[j], currentPath);
                            }
                            if (pending === 0) callback(pdfFiles);
                        } else {
                            for (var k = 0; k < batch.length; k++) {
                                allSubEntries.push(batch[k]);
                            }
                            readBatch();
                        }
                    }, function () {
                        pending--;
                        if (pending === 0) callback(pdfFiles);
                    });
                }
                readBatch();
            }
        }

        for (var i = 0; i < items.length; i++) {
            var entry = items[i].webkitGetAsEntry && items[i].webkitGetAsEntry();
            if (entry) processEntry(entry, "");
        }
        if (pending === 0) callback(pdfFiles);
    }

    function addFiles(files) {
        var list = files.length !== undefined ? files : [];
        var newEntries = [];
        for (var i = 0; i < list.length; i++) {
            var file = list[i];
            if (!file.name || !file.name.toLowerCase().endsWith(".pdf")) continue;
            var exists = uploadEntries.some(function (e) {
                return e.file.name === file.name && e.file.size === file.size;
            });
            if (!exists) {
                var categoryFromPath = "";
                var relPath = file.webkitRelativePath || file._relativePath || "";
                if (relPath) {
                    var parts = relPath.split("/");
                    if (parts.length >= 2) {
                        var folderName = parts[parts.length - 2].toUpperCase();
                        // Accept any folder name as potential category (not just known ones)
                        if (folderName && folderName.length >= 2 && folderName.length <= 10) {
                            categoryFromPath = folderName;
                            // Add to CATEGORIES_LIST if it's a new category
                            if (CATEGORIES_LIST.indexOf(folderName) < 0) {
                                CATEGORIES_LIST.push(folderName);
                            }
                        }
                    }
                }
                var entry = { file: file, category: categoryFromPath, date: "", detectedDate: "", detecting: true };
                uploadEntries.push(entry);
                newEntries.push(entry);
            }
        }
        renderFileList();
        updateDetectProgress();
        // Process files sequentially to avoid server overload
        detectFilesSequentially(newEntries, 0);
    }

    function detectFilesSequentially(entries, index) {
        if (index >= entries.length) return;
        detectFileDate(entries[index]).then(function() {
            detectFilesSequentially(entries, index + 1);
        });
    }

    function detectFileDate(entry) {
        return new Promise(function(resolve) {
            var fd = new FormData();
            fd.append("file", entry.file);

            // Create AbortController for timeout
            var controller = new AbortController();
            var timeoutId = setTimeout(function() { controller.abort(); }, 20000); // 20 second timeout

            console.log("[detect] 开始检测:", entry.file.name);

            fetch("/api/detect-info", {
                method: "POST",
                body: fd,
                signal: controller.signal
            })
                .then(function (r) {
                    clearTimeout(timeoutId);
                    if (!r.ok) {
                        console.warn("[detect] 服务器返回错误:", r.status, entry.file.name);
                        return { detected: null };
                    }
                    return r.json();
                })
                .then(function (data) {
                    entry.detecting = false;
                    if (data && data.detected) {
                        if (data.detected.date) {
                            entry.detectedDate = data.detected.date;
                            if (!entry.date) entry.date = data.detected.date;
                            console.log("[detect] 日期识别成功:", entry.file.name, "->", data.detected.date);
                        } else {
                            console.log("[detect] 未识别到日期:", entry.file.name);
                        }
                        if (data.detected.category && !entry.category) {
                            entry.category = data.detected.category;
                        }
                    } else {
                        console.warn("[detect] 无检测结果:", entry.file.name, data);
                    }
                    renderFileList();
                    updateDetectProgress();
                    resolve();
                })
                .catch(function (err) {
                    clearTimeout(timeoutId);
                    entry.detecting = false;
                    if (err.name === "AbortError") {
                        console.warn("[detect] 检测超时:", entry.file.name);
                    } else {
                        console.warn("[detect] 检测失败:", entry.file.name, err);
                    }
                    renderFileList();
                    updateDetectProgress();
                    resolve();
                });
        });
    }

    function updateDetectProgress() {
        var total = uploadEntries.length;
        var detected = uploadEntries.filter(function (e) { return !e.detecting; }).length;
        var allDone = detected === total;
        var hintEl = document.getElementById("detect-status");
        if (!hintEl) return;
        if (total === 0) {
            hintEl.textContent = "";
            hintEl.className = "detect-status";
        } else if (allDone) {
            var withCat = uploadEntries.filter(function (e) { return !!e.category; }).length;
            if (withCat === total) {
                hintEl.textContent = "就绪 — " + total + " 个文件，全部已选店铺";
                hintEl.className = "detect-status done";
            } else {
                hintEl.textContent = "识别完成，请为每个文件选择店铺 (" + withCat + "/" + total + " 已选)";
                hintEl.className = "detect-status warn";
            }
        } else {
            hintEl.textContent = "正在识别日期... " + detected + " / " + total;
            hintEl.className = "detect-status";
        }
        updateSubmitButton();
    }

    function updateSubmitButton() {
        var hasFiles = uploadEntries.length > 0;
        var anyDetecting = uploadEntries.some(function (e) { return e.detecting; });
        var btn = document.getElementById("btn-upload-submit");
        btn.disabled = !hasFiles || anyDetecting;
        if (hasFiles && anyDetecting) {
            btn.textContent = "识别中...";
        } else {
            btn.textContent = "开始提取";
        }
    }

    function renderFileList() {
        var container = document.getElementById("upload-file-list");
        if (uploadEntries.length === 0) {
            container.classList.add("hidden");
            container.innerHTML = "";
            return;
        }
        container.classList.remove("hidden");
        var html = '<div class="file-list-header">' +
            '<span class="flh-name">文件名</span>' +
            '<span class="flh-cat">店铺</span>' +
            '<span class="flh-date">日期</span>' +
            '<span class="flh-act"></span></div>';
        uploadEntries.forEach(function (entry, idx) {
            var file = entry.file;
            var sizeKB = Math.round(file.size / 1024);
            var catOptions = '<option value="">未选择</option>';
            CATEGORIES_LIST.forEach(function (c) {
                catOptions += '<option value="' + c + '"' + (entry.category === c ? ' selected' : '') + '>' + c + '</option>';
            });
            var datePlaceholder = entry.detectedDate ? entry.detectedDate : "如 4.21";
            var dateHint = "";
            if (entry.detecting) {
                dateHint = '<span class="detect-hint">识别中...</span>';
            } else if (entry.detectedDate && !entry.date) {
                dateHint = '<span class="detect-hint detected">自动: ' + esc(entry.detectedDate) + '</span>';
            }
            html += '<div class="file-row" data-idx="' + idx + '">' +
                '<span class="fl-name" title="' + esc(file.name) + '">' + esc(file.name) + ' <span class="fl-size">' + sizeKB + 'KB</span></span>' +
                '<span class="fl-cat"><select class="fl-cat-select" data-idx="' + idx + '">' + catOptions + '</select></span>' +
                '<span class="fl-date"><input type="text" class="fl-date-input" data-idx="' + idx + '" value="' + esc(entry.date) + '" placeholder="' + esc(datePlaceholder) + '">' + dateHint + '</span>' +
                '<span class="fl-act"><button class="file-item-remove" data-idx="' + idx + '">&times;</button></span>' +
                '</div>';
        });
        container.innerHTML = html;

        container.querySelectorAll(".fl-cat-select").forEach(function (sel) {
            sel.addEventListener("change", function () {
                var idx = parseInt(this.getAttribute("data-idx"));
                uploadEntries[idx].category = this.value;
                var row = this.closest(".file-row");
                if (row && this.value) row.classList.remove("row-missing");
                updateDetectProgress();
            });
        });
        container.querySelectorAll(".fl-date-input").forEach(function (inp) {
            inp.addEventListener("input", function () {
                var idx = parseInt(this.getAttribute("data-idx"));
                uploadEntries[idx].date = this.value;
            });
        });
        container.querySelectorAll(".file-item-remove").forEach(function (btn) {
            btn.addEventListener("click", function () {
                var idx = parseInt(this.getAttribute("data-idx"));
                uploadEntries.splice(idx, 1);
                renderFileList();
                updateDetectProgress();
            });
        });
    }

    function uploadFilesAction() {
        if (uploadEntries.length === 0) return;

        var missingCat = [];
        uploadEntries.forEach(function (entry, idx) {
            if (!entry.category) missingCat.push(idx);
        });
        if (missingCat.length > 0) {
            var ok = confirm("有 " + missingCat.length + " 个文件未选择店铺，将默认使用 CK 店铺。\n\n确认继续？");
            if (!ok) return;
            missingCat.forEach(function (idx) {
                uploadEntries[idx].category = "CK";
            });
            renderFileList();
        }

        var total = uploadEntries.length;
        var completed = 0;
        var results = [];

        document.getElementById("upload-progress").classList.remove("hidden");
        document.getElementById("upload-results").classList.add("hidden");
        document.getElementById("btn-upload-submit").disabled = true;
        document.getElementById("progress-fill").style.width = "0%";
        document.getElementById("progress-text").textContent = "0 / " + total;

        function uploadNext() {
            if (completed >= total) {
                showUploadResults(results);
                return;
            }

            var entry = uploadEntries[completed];
            var formData = new FormData();
            formData.append("files", entry.file);
            formData.append("category", entry.category);
            if (entry.date) formData.append("date", entry.date);

            fetch("/upload", { method: "POST", body: formData })
                .then(function (r) { return r.json(); })
                .then(function (data) {
                    if (data.results) {
                        results.push.apply(results, data.results);
                    }
                    completed++;
                    var pct = Math.round(completed / total * 100);
                    document.getElementById("progress-fill").style.width = pct + "%";
                    document.getElementById("progress-text").textContent = completed + " / " + total;
                    uploadNext();
                })
                .catch(function (err) {
                    results.push({ success: false, filename: entry.file.name, error: String(err.message || err || "上传失败") });
                    completed++;
                    var pct = Math.round(completed / total * 100);
                    document.getElementById("progress-fill").style.width = pct + "%";
                    document.getElementById("progress-text").textContent = completed + " / " + total;
                    uploadNext();
                });
        }

        uploadNext();
    }

    function showUploadResults(results) {
        var container = document.getElementById("upload-results");
        container.classList.remove("hidden");
        var html = "";
        var successCount = 0;
        var failCount = 0;
        var totalItems = 0;
        results.forEach(function (r) {
            if (r.success) {
                successCount++;
                totalItems += r.items_extracted || 0;
            } else {
                failCount++;
            }
            var icon = r.success ? '<span class="result-icon result-success">✓</span>' : '<span class="result-icon result-error">✗</span>';
            var detail = r.success
                ? '提取 ' + r.items_extracted + ' 条 · ' + r.category + ' · ' + r.date
                : r.error;
            html += '<div class="result-item">' + icon +
                '<span class="file-item-name">' + esc(r.filename) + '</span>' +
                '<span class="file-item-info">' + detail + '</span></div>';
        });
        var summaryHtml = '<div class="result-summary">' +
            '提取完成：' + successCount + ' 个文件成功，共 ' + totalItems + ' 条数据' +
            (failCount > 0 ? '，' + failCount + ' 个失败' : '') +
            '</div>';
        container.innerHTML = summaryHtml + html;

        if (successCount > 0) {
            refresh();
        }

        var btn = document.getElementById("btn-upload-submit");
        btn.disabled = false;
        var seconds = 3;
        btn.textContent = "完成 (" + seconds + "s)";
        var timer = setInterval(function () {
            seconds--;
            if (seconds <= 0) {
                clearInterval(timer);
                closeUploadModal();
            } else {
                btn.textContent = "完成 (" + seconds + "s)";
            }
        }, 1000);
        btn.onclick = function () {
            clearInterval(timer);
            closeUploadModal();
        };
    }

    function setActivePreset(preset) {
        activePreset = preset;
        document.querySelectorAll(".preset-btn").forEach(function (b) {
            b.classList.toggle("active", b.getAttribute("data-preset") === preset);
        });
        var customEl = document.getElementById("custom-date-range");
        var dropdownEl = document.getElementById("date-dropdown");
        if (preset === "custom") {
            customEl.classList.remove("hidden");
            if (dropdownEl) dropdownEl.classList.add("hidden");
        } else if (preset === "pick") {
            customEl.classList.add("hidden");
            if (dropdownEl) {
                var isHidden = dropdownEl.classList.contains("hidden");
                if (isHidden) {
                    dropdownEl.classList.remove("hidden");
                } else {
                    dropdownEl.classList.add("hidden");
                }
            }
        } else {
            customEl.classList.add("hidden");
            if (dropdownEl) dropdownEl.classList.add("hidden");
        }
    }

    function _parseDate(d) {
        if (!d) return null;
        var parts = d.split(".");
        if (parts.length < 2) return null;
        return { m: parseInt(parts[0]), d: parseInt(parts[1]) };
    }

    function _dateToNum(d) {
        var p = _parseDate(d);
        if (!p) return 0;
        return p.m * 100 + p.d;
    }

    function _getDateRange(preset) {
        if (preset === "all" || !allDates.length) return { from: "", to: "" };
        if (preset === "custom") {
            return {
                from: document.getElementById("filter-date-from").value,
                to: document.getElementById("filter-date-to").value,
            };
        }
        if (preset === "pick") {
            var picked = [];
            for (var d in selectedDates) {
                if (selectedDates[d]) picked.push(d);
            }
            if (picked.length === 0) return { from: "", to: "" };
            picked.sort(function (a, b) { return _dateToNum(a) - _dateToNum(b); });
            return { dates: picked.join(",") };
        }

        var lastDate = allDates[allDates.length - 1];
        var lp = _parseDate(lastDate);
        if (!lp) return { from: "", to: "" };

        if (preset === "today") {
            return { from: lastDate, to: lastDate };
        }

        var days = preset === "7d" ? 7 : 30;
        var targetD = lp.d - days;
        var targetM = lp.m;
        while (targetD <= 0) {
            targetM--;
            if (targetM <= 0) { targetM = 12; }
            targetD += [0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][targetM];
        }
        var fromStr = targetM + "." + targetD;

        var found = "";
        for (var i = 0; i < allDates.length; i++) {
            if (_dateToNum(allDates[i]) >= _dateToNum(fromStr)) {
                found = allDates[i];
                break;
            }
        }
        return { from: found || allDates[0], to: lastDate };
    }

    function collectFilters() {
        currentFilters = {};
        var range = _getDateRange(activePreset);
        if (range.dates) {
            currentFilters.dates = range.dates;
        } else {
            if (range.from) currentFilters.date_from = range.from;
            if (range.to) currentFilters.date_to = range.to;
        }

        var selected = [];
        for (var shop in selectedShops) {
            if (selectedShops[shop]) selected.push(shop);
        }
        if (selected.length > 0) currentFilters.category = selected.join(",");
    }

    function resetFilters() {
        setActivePreset("all");
        document.getElementById("filter-date-from").value = "";
        document.getElementById("filter-date-to").value = "";
        selectedDates = {};
        for (var shop in selectedShops) {
            selectedShops[shop] = false;
        }
        document.querySelectorAll("#filter-shop-capsules .capsule").forEach(function (c) {
            c.classList.remove("selected");
        });
        currentFilters = {};
    }

    function buildQueryString() {
        var params = [];
        for (var k in currentFilters) {
            if (currentFilters[k]) params.push(k + "=" + encodeURIComponent(currentFilters[k]));
        }
        return params.length > 0 ? "?" + params.join("&") : "";
    }

    function refresh() {
        collectFilters();
        loadSummary();
        var activeTab = document.querySelector(".nav-tab.active");
        if (activeTab) {
            var tab = activeTab.getAttribute("data-tab");
            if (tab === "shop") loadShopAnalysis();
            if (tab === "issues") loadIssues();
        }
    }

    function initChart(id) {
        var el = document.getElementById(id);
        if (!el) return null;
        if (typeof echarts === "undefined") return null;
        if (charts[id]) {
            charts[id].dispose();
        }
        charts[id] = echarts.init(el);
        return charts[id];
    }

    function resizeAllCharts() {
        for (var k in charts) {
            if (charts[k]) charts[k].resize();
        }
    }

    function loadSummary() {
        var qs = buildQueryString();
        fetch("/api/summary" + qs)
            .then(function (r) { return r.json(); })
            .then(function (data) {
                allDates = data.options.dates || [];
                try { renderKPI(data.summary); } catch (e) { console.error("KPI error:", e); }
                try { populateCapsuleFilters(data.options); } catch (e) { console.error("Filter error:", e); }
                try { populateDateSelects(data.options.dates); } catch (e) { console.error("Date error:", e); }
                try { renderOverviewCharts(data.charts); } catch (e) { console.error("Chart error:", e); }
                try { loadTableData(); } catch (e) { console.error("Table error:", e); }
            })
            .catch(function (err) {
                console.error("Failed to load summary:", err);
            });
    }

    function loadShopAnalysis() {
        var qs = buildQueryString();
        fetch("/api/shop-analysis" + qs)
            .then(function (r) { return r.json(); })
            .then(function (data) {
                window._shopData = data;
                renderShopBarChart(data);
                renderCrossTable(data);
                renderShopAreaChart(data);
            })
            .catch(function (err) {
                console.error("Failed to load shop analysis:", err);
            });
    }

    function loadIssues() {
        var qs = buildQueryString();
        fetch("/api/issues" + qs)
            .then(function (r) { return r.json(); })
            .then(function (data) {
                issuesData = data.issues;
                issuesPage = 1;
                renderIssues();
            })
            .catch(function (err) {
                console.error("Failed to load issues:", err);
            });
    }

    function loadTableData() {
        var qs = buildQueryString();
        fetch("/api/data" + qs + (qs ? "&" : "?") + "per_page=10000")
            .then(function (r) { return r.json(); })
            .then(function (data) {
                allRecords = data.records;
                tablePage = 1;
                renderTable();
            })
            .catch(function (err) {
                console.error("Failed to load table data:", err);
            });
    }

    function renderKPI(summary) {
        document.querySelector("#kpi-qty .kpi-value").textContent = formatNumber(summary.total_quantity);
        document.querySelector("#kpi-orders .kpi-value").textContent = formatNumber(summary.unique_orders);
        document.querySelector("#kpi-sku .kpi-value").textContent = formatNumber(summary.unique_skus);
    }

    function populateCapsuleFilters(options) {
        var container = document.getElementById("filter-shop-capsules");
        var categories = options.categories || [];

        if (Object.keys(selectedShops).length === 0) {
            categories.forEach(function (c) { selectedShops[c] = false; });
        }

        container.innerHTML = "";
        categories.forEach(function (cat) {
            var btn = document.createElement("span");
            btn.className = "capsule" + (selectedShops[cat] ? " selected" : "");
            btn.textContent = cat;
            btn.addEventListener("click", function () {
                selectedShops[cat] = !selectedShops[cat];
                this.classList.toggle("selected");
                refresh();
            });
            container.appendChild(btn);
        });
    }

    function populateDateSelects(dates) {
        var fromSel = document.getElementById("filter-date-from");
        var toSel = document.getElementById("filter-date-to");
        var valFrom = fromSel.value;
        var valTo = toSel.value;
        fromSel.innerHTML = '<option value="">起始</option>';
        toSel.innerHTML = '<option value="">结束</option>';
        (dates || []).forEach(function (d) {
            fromSel.innerHTML += '<option value="' + esc(d) + '">' + esc(d) + '</option>';
            toSel.innerHTML += '<option value="' + esc(d) + '">' + esc(d) + '</option>';
        });
        fromSel.value = valFrom;
        toSel.value = valTo;

        renderDateList(dates || []);
    }

    function renderDateList(dates) {
        var listEl = document.getElementById("date-list");
        if (!listEl) return;
        listEl.innerHTML = "";
        dates.forEach(function (d) {
            var item = document.createElement("div");
            item.className = "date-item" + (selectedDates[d] ? " selected" : "");
            item.setAttribute("data-date", d);
            item.innerHTML = '<span class="check"></span><span>' + esc(d) + '</span>';
            item.addEventListener("click", function () {
                selectedDates[d] = !selectedDates[d];
                this.classList.toggle("selected");
                collectFilters();
                refresh();
            });
            listEl.appendChild(item);
        });

        var searchEl = document.getElementById("date-search");
        if (searchEl && !searchEl._bound) {
            searchEl._bound = true;
            searchEl.addEventListener("input", function () {
                var q = this.value.trim();
                var items = listEl.querySelectorAll(".date-item");
                items.forEach(function (item) {
                    var dateVal = item.getAttribute("data-date");
                    item.style.display = (!q || dateVal.indexOf(q) >= 0) ? "" : "none";
                });
            });
        }
    }

    function renderOverviewCharts(chartData) {
        renderDateChart(chartData);
        renderStyleChart(chartData);
        renderColorChart(chartData);
        renderSizeChart(chartData);
        renderPatternChart(chartData);
        renderHeatmapChart(chartData);
    }

    function renderDateChart(d) {
        var c = initChart("chart-date");
        if (!c) return;
        var series = d.categories.map(function (cat, i) {
            return {
                name: cat,
                type: "line",
                smooth: true,
                symbol: "circle",
                symbolSize: 6,
                data: d.date_series[cat] || [],
                itemStyle: { color: COLORS[i % COLORS.length] },
                lineStyle: { width: 2 },
            };
        });
        c.setOption({
            tooltip: { trigger: "axis" },
            legend: { data: d.categories, bottom: 0, itemWidth: 12, itemHeight: 12 },
            grid: { left: 50, right: 16, top: 16, bottom: 40 },
            xAxis: { type: "category", data: d.dates, axisLabel: { rotate: 30, fontSize: 11 } },
            yAxis: { type: "value", name: "数量", splitLine: { lineStyle: { type: "dashed" } } },
            series: series,
        }, true);
    }

    function renderStyleChart(d) {
        var c = initChart("chart-style");
        if (!c) return;
        var data = d.styles.labels.map(function (label, i) {
            return { name: label, value: d.styles.values[i] };
        });
        c.setOption({
            tooltip: { trigger: "item", formatter: "{b}: {c} ({d}%)" },
            series: [{
                type: "pie",
                radius: ["30%", "65%"],
                data: data,
                label: { formatter: "{b}\n{d}%", fontSize: 11 },
                itemStyle: { borderRadius: 4 },
            }],
        }, true);
    }

    function renderColorChart(d) {
        var c = initChart("chart-color");
        if (!c) return;
        var labels = d.colors.labels.slice(0, 15).reverse();
        var values = d.colors.values.slice(0, 15).reverse();
        c.setOption({
            tooltip: { trigger: "axis" },
            grid: { left: 80, right: 16, top: 10, bottom: 30 },
            xAxis: { type: "value" },
            yAxis: { type: "category", data: labels, axisLabel: { fontSize: 11 } },
            series: [{
                type: "bar",
                data: values,
                itemStyle: {
                    color: function (p) { return COLORS[p.dataIndex % COLORS.length]; },
                    borderRadius: [0, 4, 4, 0],
                },
            }],
        }, true);
    }

    function renderSizeChart(d) {
        var c = initChart("chart-size");
        if (!c) return;
        c.setOption({
            tooltip: { trigger: "axis" },
            grid: { left: 60, right: 16, top: 10, bottom: 30 },
            xAxis: { type: "category", data: d.sizes.labels, axisLabel: { fontSize: 11 } },
            yAxis: { type: "value", splitLine: { lineStyle: { type: "dashed" } } },
            series: [{
                type: "bar",
                data: d.sizes.values,
                itemStyle: {
                    color: function (p) { return COLORS[p.dataIndex % COLORS.length]; },
                    borderRadius: [4, 4, 0, 0],
                },
            }],
        }, true);
    }

    function renderPatternChart(d) {
        var c = initChart("chart-pattern");
        if (!c) return;
        var labels = d.patterns.labels.slice(0, 20).reverse();
        var values = d.patterns.values.slice(0, 20).reverse();
        c.setOption({
            tooltip: { trigger: "axis" },
            grid: { left: 100, right: 16, top: 10, bottom: 30 },
            xAxis: { type: "value" },
            yAxis: { type: "category", data: labels, axisLabel: { fontSize: 11 } },
            series: [{
                type: "bar",
                data: values,
                itemStyle: {
                    color: function (p) { return COLORS[p.dataIndex % COLORS.length]; },
                    borderRadius: [0, 4, 4, 0],
                },
            }],
        }, true);
    }

    function renderHeatmapChart(d) {
        var c = initChart("chart-heatmap");
        if (!c) return;
        var hm = d.color_size_heatmap;
        var maxVal = 0;
        hm.data.forEach(function (item) { if (item[2] > maxVal) maxVal = item[2]; });

        c.setOption({
            tooltip: {
                formatter: function (p) {
                    return hm.sizes[p.data[0]] + " x " + hm.colors[p.data[1]] + ": " + p.data[2];
                },
            },
            grid: { left: 80, right: 60, top: 10, bottom: 50 },
            xAxis: { type: "category", data: hm.sizes, axisLabel: { rotate: 30, fontSize: 11 } },
            yAxis: { type: "category", data: hm.colors, axisLabel: { fontSize: 11 } },
            visualMap: {
                min: 0,
                max: maxVal || 100,
                calculable: true,
                orient: "vertical",
                right: 0,
                top: "center",
                inRange: { color: ["#f0f4ff", "#4f6ef7"] },
            },
            series: [{
                type: "heatmap",
                data: hm.data,
                label: { show: true, fontSize: 10 },
                emphasis: { itemStyle: { shadowBlur: 6, shadowColor: "rgba(0,0,0,0.2)" } },
            }],
        }, true);
    }

    function renderShopBarChart(data) {
        var c = initChart("chart-shop-bar");
        if (!c) return;
        var shops = data.shops;
        var dates = data.dates;
        var series;

        if (shopBarMode === "stack") {
            series = shops.map(function (shop, i) {
                return {
                    name: shop,
                    type: "bar",
                    stack: "total",
                    data: dates.map(function (d) { return data.daily_matrix[d][shop] || 0; }),
                    itemStyle: { color: COLORS[i % COLORS.length] },
                };
            });
        } else {
            series = shops.map(function (shop, i) {
                return {
                    name: shop,
                    type: "bar",
                    data: dates.map(function (d) { return data.daily_matrix[d][shop] || 0; }),
                    itemStyle: { color: COLORS[i % COLORS.length] },
                };
            });
        }

        c.setOption({
            tooltip: { trigger: "axis" },
            legend: { data: shops, bottom: 0, itemWidth: 12, itemHeight: 12 },
            grid: { left: 50, right: 16, top: 16, bottom: 40 },
            xAxis: { type: "category", data: dates, axisLabel: { rotate: 30, fontSize: 11 } },
            yAxis: { type: "value", name: "数量", splitLine: { lineStyle: { type: "dashed" } } },
            series: series,
        }, true);
    }

    function renderCrossTable(data) {
        var shops = data.shops;
        var dates = data.dates;
        var matrix = data.daily_matrix;
        var table = document.getElementById("cross-table");

        var html = "<thead><tr><th>日期</th>";
        shops.forEach(function (s) { html += "<th>" + esc(s) + "</th>"; });
        html += "<th>合计</th></tr></thead><tbody>";

        var colTotals = {};
        shops.forEach(function (s) { colTotals[s] = 0; });
        var grandTotal = 0;

        dates.forEach(function (d) {
            html += "<tr><td>" + esc(d) + "</td>";
            var rowTotal = 0;
            shops.forEach(function (s) {
                var v = matrix[d][s] || 0;
                html += "<td>" + formatNumber(v) + "</td>";
                colTotals[s] += v;
                rowTotal += v;
            });
            html += "<td>" + formatNumber(rowTotal) + "</td></tr>";
            grandTotal += rowTotal;
        });

        html += '<tr class="total-row"><td>合计</td>';
        shops.forEach(function (s) { html += "<td>" + formatNumber(colTotals[s]) + "</td>"; });
        html += "<td>" + formatNumber(grandTotal) + "</td></tr>";
        html += "</tbody>";

        table.innerHTML = html;
    }

    function renderShopAreaChart(data) {
        var c = initChart("chart-shop-area");
        if (!c) return;
        var shops = data.shops;
        var dates = data.dates;

        var series = shops.map(function (shop, i) {
            return {
                name: shop,
                type: "line",
                stack: "pct",
                areaStyle: {},
                smooth: true,
                symbol: "none",
                data: dates.map(function (d) {
                    var total = 0;
                    shops.forEach(function (s) { total += (data.daily_matrix[d][s] || 0); });
                    return total > 0 ? Math.round((data.daily_matrix[d][shop] || 0) / total * 100) : 0;
                }),
                itemStyle: { color: COLORS[i % COLORS.length] },
            };
        });

        c.setOption({
            tooltip: { trigger: "axis", formatter: function (params) {
                var tip = params[0].axisValue + "<br/>";
                params.forEach(function (p) { tip += p.marker + " " + p.seriesName + ": " + p.value + "%<br/>"; });
                return tip;
            }},
            legend: { data: shops, bottom: 0, itemWidth: 12, itemHeight: 12 },
            grid: { left: 50, right: 16, top: 16, bottom: 40 },
            xAxis: { type: "category", data: dates, axisLabel: { rotate: 30, fontSize: 11 } },
            yAxis: { type: "value", name: "%", max: 100, splitLine: { lineStyle: { type: "dashed" } } },
            series: series,
        }, true);
    }

    function renderIssues() {
        var total = issuesData.length;
        document.getElementById("issues-count").textContent = total + " 条";

        var missingStyle = 0, missingColor = 0, missingSize = 0;
        issuesData.forEach(function (r) {
            if (r.missing.indexOf("款式") >= 0) missingStyle++;
            if (r.missing.indexOf("颜色") >= 0) missingColor++;
            if (r.missing.indexOf("尺码") >= 0) missingSize++;
        });

        var summaryHtml = "";
        if (missingStyle) summaryHtml += '<div class="issue-stat">缺失款式<strong>' + missingStyle + '</strong></div>';
        if (missingColor) summaryHtml += '<div class="issue-stat">缺失颜色<strong>' + missingColor + '</strong></div>';
        if (missingSize) summaryHtml += '<div class="issue-stat">缺失尺码<strong>' + missingSize + '</strong></div>';
        document.getElementById("issues-summary").innerHTML = summaryHtml;

        var perPage = 50;
        var totalPages = Math.ceil(total / perPage);
        if (issuesPage > totalPages) issuesPage = totalPages || 1;
        var start = (issuesPage - 1) * perPage;
        var pageData = issuesData.slice(start, start + perPage);

        var tbody = document.getElementById("issues-body");
        tbody.innerHTML = pageData.map(function (r) {
            var tags = r.missing.map(function (m) { return '<span class="tag-missing">' + esc(m) + '</span>'; }).join("");
            return "<tr>" +
                "<td>" + esc(r.source_date) + "</td>" +
                "<td>" + esc(r.source_category) + "</td>" +
                "<td>" + esc(r.order_no || "-") + "</td>" +
                "<td>" + esc(r.sku_code || "-") + "</td>" +
                "<td>" + esc(r.attribute_set) + "</td>" +
                "<td>" + esc(r.style || "-") + "</td>" +
                "<td>" + esc(r.color_cn || "-") + "</td>" +
                "<td>" + esc(r.size || "-") + "</td>" +
                '<td class="num">' + r.quantity + "</td>" +
                "<td>" + tags + "</td>" +
                "</tr>";
        }).join("");

        renderIssuesPagination(totalPages);
    }

    function renderIssuesPagination(totalPages) {
        var div = document.getElementById("issues-pagination");
        if (totalPages <= 1) { div.innerHTML = ""; return; }

        var html = '<button ' + (issuesPage <= 1 ? "disabled" : "") + ' data-p="' + (issuesPage - 1) + '">上一页</button>';
        var start = Math.max(1, issuesPage - 3);
        var end = Math.min(totalPages, issuesPage + 3);
        for (var i = start; i <= end; i++) {
            html += '<button class="' + (i === issuesPage ? "active" : "") + '" data-p="' + i + '">' + i + '</button>';
        }
        html += '<button ' + (issuesPage >= totalPages ? "disabled" : "") + ' data-p="' + (issuesPage + 1) + '">下一页</button>';
        div.innerHTML = html;

        div.querySelectorAll("button").forEach(function (btn) {
            btn.addEventListener("click", function () {
                issuesPage = parseInt(this.getAttribute("data-p"));
                renderIssues();
            });
        });
    }

    function renderTable() {
        var records = allRecords.slice();
        if (tableSearchText) {
            records = records.filter(function (r) {
                return (r.sku_code && r.sku_code.toLowerCase().indexOf(tableSearchText) >= 0) ||
                    (r.order_no && r.order_no.toLowerCase().indexOf(tableSearchText) >= 0) ||
                    (r.color_cn && r.color_cn.toLowerCase().indexOf(tableSearchText) >= 0) ||
                    (r.source_category && r.source_category.toLowerCase().indexOf(tableSearchText) >= 0);
            });
        }

        records.sort(function (a, b) {
            var av = a[tableSort.field] || "";
            var bv = b[tableSort.field] || "";
            if (tableSort.field === "quantity") {
                av = parseInt(av) || 0;
                bv = parseInt(bv) || 0;
            }
            if (av < bv) return tableSort.asc ? -1 : 1;
            if (av > bv) return tableSort.asc ? 1 : -1;
            return 0;
        });

        var total = records.length;
        var perPage = 100;
        var totalPages = Math.ceil(total / perPage);
        if (tablePage > totalPages) tablePage = totalPages || 1;
        var start = (tablePage - 1) * perPage;
        var pageData = records.slice(start, start + perPage);

        document.getElementById("table-count").textContent = formatNumber(total) + " 条";

        var tbody = document.getElementById("table-body");
        tbody.innerHTML = pageData.map(function (r) {
            return "<tr>" +
                "<td>" + esc(r.source_date) + "</td>" +
                "<td>" + esc(r.source_category) + "</td>" +
                "<td>" + esc(r.sku_code) + "</td>" +
                "<td>" + esc(r.style || "-") + "</td>" +
                "<td>" + esc(r.color_cn || "-") + "</td>" +
                "<td>" + esc(r.size || "-") + "</td>" +
                '<td class="num">' + r.quantity + "</td>" +
                "<td>" + esc(r.order_no) + "</td>" +
                "</tr>";
        }).join("");

        renderPagination(totalPages);
    }

    function renderPagination(totalPages) {
        var div = document.getElementById("table-pagination");
        if (totalPages <= 1) { div.innerHTML = ""; return; }

        var html = '<button ' + (tablePage <= 1 ? "disabled" : "") + ' data-p="' + (tablePage - 1) + '">上一页</button>';
        var start = Math.max(1, tablePage - 3);
        var end = Math.min(totalPages, tablePage + 3);
        for (var i = start; i <= end; i++) {
            html += '<button class="' + (i === tablePage ? "active" : "") + '" data-p="' + i + '">' + i + '</button>';
        }
        html += '<button ' + (tablePage >= totalPages ? "disabled" : "") + ' data-p="' + (tablePage + 1) + '">下一页</button>';
        div.innerHTML = html;

        div.querySelectorAll("button").forEach(function (btn) {
            btn.addEventListener("click", function () {
                tablePage = parseInt(this.getAttribute("data-p"));
                renderTable();
            });
        });
    }

    function exportCSV() {
        var records = allRecords;
        if (!records.length) return;
        var headers = ["source_date", "source_category", "sku_code", "style", "color_cn", "size", "quantity", "order_no"];
        downloadCSV(headers, records, "data_export.csv");
    }

    function exportIssuesCSV() {
        if (!issuesData.length) return;
        var headers = ["source_date", "source_category", "order_no", "sku_code", "attribute_set", "style", "color_cn", "size", "quantity", "missing"];
        var records = issuesData.map(function (r) {
            return Object.assign({}, r, { missing: r.missing.join("/") });
        });
        downloadCSV(headers, records, "issues_export.csv");
    }

    function downloadCSV(headers, records, filename) {
        var csv = "\uFEFF" + headers.join(",") + "\n";
        records.forEach(function (r) {
            csv += headers.map(function (h) {
                var v = r[h] || "";
                return '"' + String(v).replace(/"/g, '""') + '"';
            }).join(",") + "\n";
        });
        var blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
        var link = document.createElement("a");
        link.href = URL.createObjectURL(blob);
        link.download = filename;
        link.click();
    }

    // --- AI Analysis ---
    var _aiCache = {};    // { topic: markdownString }
    var _aiStreams = {};   // { topic: EventSource }

    function switchAITab(topic) {
        document.querySelectorAll(".ai-topic-tab").forEach(function (t) {
            t.classList.toggle("active", t.getAttribute("data-topic") === topic);
        });
        document.querySelectorAll("#tab-ai .ai-panel").forEach(function (p) {
            p.classList.toggle("active", p.getAttribute("data-panel") === topic);
        });
    }

    function setAIPanelState(topic, state) {
        var panel = document.querySelector('.ai-panel[data-panel="' + topic + '"]');
        if (!panel) return;
        panel.querySelector(".ai-panel-idle").classList.toggle("hidden", state !== "idle");
        panel.querySelector(".ai-panel-loading").classList.toggle("hidden", state !== "loading");
        panel.querySelector(".ai-panel-result").classList.toggle("hidden", state !== "done");
    }

    function markTopicDone(topic) {
        var tab = document.querySelector('.ai-topic-tab[data-topic="' + topic + '"]');
        if (tab && !tab.querySelector(".tab-done")) {
            var badge = document.createElement("span");
            badge.className = "tab-done";
            tab.appendChild(badge);
        }
    }

    function startAIAnalysis(topic) {
        // Close any existing stream for this topic
        if (_aiStreams[topic]) {
            _aiStreams[topic].close();
            _aiStreams[topic] = null;
        }

        setAIPanelState(topic, "loading");

        var panel = document.querySelector('.ai-panel[data-panel="' + topic + '"]');
        var resultEl = panel.querySelector(".ai-panel-result .ai-result-content");
        var loadingEl = panel.querySelector(".ai-panel-loading .ai-loading-inline");
        resultEl.innerHTML = "";
        loadingEl.textContent = "AI 正在分析中，请稍候...";

        var params = [];
        for (var k in currentFilters) {
            if (currentFilters[k]) params.push(k + "=" + encodeURIComponent(currentFilters[k]));
        }
        params.push("topic=" + encodeURIComponent(topic));

        var url = "/api/ai-analysis?" + params.join("&");
        var es = new EventSource(url);
        _aiStreams[topic] = es;

        var markdown = "";
        var done = false;
        var contentStarted = false;

        es.onmessage = function (e) {
            if (done) return;
            var data;
            try { data = JSON.parse(e.data); } catch (err) { return; }

            if (data.error) {
                es.close();
                _aiStreams[topic] = null;
                done = true;
                setAIPanelState(topic, "idle");
                resultEl.innerHTML = '<div class="ai-error">' + esc(data.error) + '</div>';
                panel.querySelector(".ai-panel-idle").classList.add("hidden");
                panel.querySelector(".ai-panel-result").classList.remove("hidden");
                return;
            }

            if (data.done) {
                es.close();
                _aiStreams[topic] = null;
                done = true;
                _aiCache[topic] = markdown;
                setAIPanelState(topic, "done");
                markTopicDone(topic);
                return;
            }

            if (data.thinking) {
                loadingEl.textContent = "AI 正在深度思考中，请稍候...";
                return;
            }

            if (data.thinking_done || data.chunk) {
                if (!contentStarted) {
                    contentStarted = true;
                    setAIPanelState(topic, "done");
                }
                if (data.chunk) {
                    markdown += data.chunk;
                    resultEl.innerHTML = renderMarkdown(markdown);
                    resultEl.scrollTop = resultEl.scrollHeight;
                }
            }
        };

        es.onerror = function () {
            if (!done) {
                es.close();
                _aiStreams[topic] = null;
                done = true;
                if (!contentStarted) {
                    setAIPanelState(topic, "idle");
                }
            }
        };
    }

    function stopAIAnalysis(topic) {
        if (_aiStreams[topic]) {
            _aiStreams[topic].close();
            _aiStreams[topic] = null;
        }
        var panel = document.querySelector('.ai-panel[data-panel="' + topic + '"]');
        if (panel) {
            var resultEl = panel.querySelector(".ai-panel-result .ai-result-content");
            var markdown = resultEl.textContent || "";
            if (markdown.trim()) {
                _aiCache[topic] = markdown;
                resultEl.innerHTML += '<p style="color:var(--text-sec);font-style:italic;margin-top:8px;">（已停止）</p>';
                setAIPanelState(topic, "done");
                markTopicDone(topic);
            } else {
                setAIPanelState(topic, "idle");
            }
        }
    }

    function startAICustomAnalysis(question) {
        var container = document.getElementById("ai-custom-result");
        var loadingEl = container.querySelector(".ai-panel-loading");
        var resultPanel = container.querySelector(".ai-panel-result");
        var resultEl = resultPanel.querySelector(".ai-result-content");
        var titleEl = container.querySelector(".ai-custom-title");

        container.classList.remove("hidden");
        loadingEl.classList.remove("hidden");
        resultPanel.classList.add("hidden");
        resultEl.innerHTML = "";
        titleEl.textContent = "提问：" + question;

        // Close existing custom stream
        if (_aiStreams["custom"]) {
            _aiStreams["custom"].close();
            _aiStreams["custom"] = null;
        }

        var params = [];
        for (var k in currentFilters) {
            if (currentFilters[k]) params.push(k + "=" + encodeURIComponent(currentFilters[k]));
        }
        params.push("topic=custom");
        params.push("question=" + encodeURIComponent(question));

        var url = "/api/ai-analysis?" + params.join("&");
        var es = new EventSource(url);
        _aiStreams["custom"] = es;

        var markdown = "";
        var done = false;
        var contentStarted = false;

        es.onmessage = function (e) {
            if (done) return;
            var data;
            try { data = JSON.parse(e.data); } catch (err) { return; }

            if (data.error) {
                es.close();
                _aiStreams["custom"] = null;
                done = true;
                loadingEl.classList.add("hidden");
                resultPanel.classList.remove("hidden");
                resultEl.innerHTML = '<div class="ai-error">' + esc(data.error) + '</div>';
                return;
            }

            if (data.done) {
                es.close();
                _aiStreams["custom"] = null;
                done = true;
                loadingEl.classList.add("hidden");
                resultPanel.classList.remove("hidden");
                return;
            }

            if (data.thinking) {
                loadingEl.querySelector(".ai-loading-inline").textContent = "AI 正在深度思考中，请稍候...";
                return;
            }

            if (data.thinking_done || data.chunk) {
                if (!contentStarted) {
                    contentStarted = true;
                    loadingEl.classList.add("hidden");
                    resultPanel.classList.remove("hidden");
                }
                if (data.chunk) {
                    markdown += data.chunk;
                    resultEl.innerHTML = renderMarkdown(markdown);
                    resultEl.scrollTop = resultEl.scrollHeight;
                }
            }
        };

        es.onerror = function () {
            if (!done) {
                es.close();
                _aiStreams["custom"] = null;
                done = true;
                loadingEl.classList.add("hidden");
                if (!contentStarted) {
                    container.classList.add("hidden");
                } else {
                    resultPanel.classList.remove("hidden");
                }
            }
        };
    }

    function renderMarkdown(text) {
        var html = esc(text);

        // Headers
        html = html.replace(/^### (.+)$/gm, "<h3>$1</h3>");
        html = html.replace(/^## (.+)$/gm, "<h2>$1</h2>");

        // Bold
        html = html.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");

        // Unordered lists
        html = html.replace(/^[\-\*] (.+)$/gm, "<li>$1</li>");
        html = html.replace(/((?:<li>.*<\/li>\n?)+)/g, "<ul>$1</ul>");

        // Ordered lists
        html = html.replace(/^\d+\. (.+)$/gm, "<li>$1</li>");

        // Paragraphs (double newline)
        html = html.replace(/\n\n/g, "</p><p>");
        html = "<p>" + html + "</p>";

        // Single newlines to <br> (but not inside tags)
        html = html.replace(/\n/g, "<br>");

        // Clean up empty paragraphs
        html = html.replace(/<p>\s*<\/p>/g, "");
        html = html.replace(/<p>\s*(<h[23]>)/g, "$1");
        html = html.replace(/(<\/h[23]>)\s*<\/p>/g, "$1");
        html = html.replace(/<p>\s*(<ul>)/g, "$1");
        html = html.replace(/(<\/ul>)\s*<\/p>/g, "$1");

        return html;
    }

    function formatNumber(n) {
        return n == null ? "0" : n.toLocaleString();
    }

    function esc(s) {
        if (!s) return "";
        var d = document.createElement("div");
        d.textContent = s;
        return d.innerHTML;
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();


// ---------------------------------------------------------------------------
// InventoryModule — 库存统计前端模块
// ---------------------------------------------------------------------------
const InventoryModule = (function() {
    let initialized = false;
    let currentPage = 1;
    const pageSize = 50;
    let viewMode = 'group';
    let allItemsCache = [];

    function init() {
        if (initialized) { loadSummary(); loadList(); return; }
        initialized = true;
        bindEvents();
        loadSummary();
        loadFilterOptions();
        loadList();
    }

    function bindEvents() {
        document.querySelectorAll('.inv-tab-btn').forEach(btn => {
            btn.addEventListener('click', () => {
                document.querySelectorAll('.inv-tab-btn').forEach(b => b.classList.remove('active'));
                document.querySelectorAll('.inv-tab-panel').forEach(p => p.classList.remove('active'));
                btn.classList.add('active');
                const tab = btn.dataset.invTab;
                document.getElementById('inv-tab-' + tab).classList.add('active');
                if (tab === 'pending') loadPending();
                else if (tab === 'ai-sugg') loadAiSuggestions();
                else if (tab === 'audit') loadAudit();
                else if (tab === 'history') loadHistory();
            });
        });

        const kwInput = document.getElementById('inv-keyword');
        if (kwInput) kwInput.addEventListener('input', debounce(() => { currentPage = 1; loadList(); }, 300));
        ['inv-style-filter','inv-color-filter','inv-size-filter','inv-alert-filter'].forEach(id => {
            const el = document.getElementById(id);
            if (el) el.addEventListener('change', () => { currentPage = 1; loadList(); });
        });

        const btnReset = document.getElementById('btn-inv-reset-filter');
        if (btnReset) btnReset.addEventListener('click', resetFilters);

        document.querySelectorAll('.inv-view-btn').forEach(btn => {
            btn.addEventListener('click', () => {
                document.querySelectorAll('.inv-view-btn').forEach(b => b.classList.remove('active'));
                btn.classList.add('active');
                viewMode = btn.dataset.view;
                renderCurrentView();
            });
        });

        const btnActivate = document.getElementById('btn-inv-activate');
        const btnAdd = document.getElementById('btn-inv-add');
        const btnSettings = document.getElementById('btn-inv-settings');
        const btnAutoDetect = document.getElementById('btn-inv-auto-detect');
        if (btnActivate) btnActivate.addEventListener('click', doActivate);
        if (btnAdd) btnAdd.addEventListener('click', showCreateModal);
        if (btnSettings) btnSettings.addEventListener('click', showSettingsModal);
        if (btnAutoDetect) btnAutoDetect.addEventListener('click', autoDetect);
        const btnImport = document.getElementById('btn-inv-table-import');
        if (btnImport) btnImport.addEventListener('click', showImportModal);

        // Clear all items
        const btnClearAll = document.getElementById('btn-inv-clear-all');
        if (btnClearAll) btnClearAll.addEventListener('click', clearAllItems);

        // Create item modal
        const btnCreateClose = document.getElementById('btn-create-close');
        if (btnCreateClose) btnCreateClose.addEventListener('click', closeCreateModal);
        const btnCreateCancel = document.getElementById('btn-create-cancel');
        if (btnCreateCancel) btnCreateCancel.addEventListener('click', closeCreateModal);
        const btnCreateSubmit = document.getElementById('btn-create-submit');
        if (btnCreateSubmit) btnCreateSubmit.addEventListener('click', submitCreateItem);
        const createOverlay = document.getElementById('inv-create-overlay');
        if (createOverlay) createOverlay.addEventListener('click', function(e) { if (e.target === this) closeCreateModal(); });
        // Enter to submit in create form
        ['create-style', 'create-color', 'create-size', 'create-qty', 'create-prod', 'create-threshold'].forEach(id => {
            const el = document.getElementById(id);
            if (el) el.addEventListener('keydown', function(e) { if (e.key === 'Enter') submitCreateItem(); });
        });
    }

    function debounce(fn, ms) { let t; return function() { clearTimeout(t); t = setTimeout(fn, ms); }; }

    async function api(url, opts) {
        const res = await fetch(url, opts);
        const data = await res.json();
        if (!res.ok && data.error) { toast(data.error.message || 'Error', 'error'); throw data; }
        return data;
    }

    function toast(msg, type) {
        const el = document.createElement('div');
        el.className = 'inv-toast';
        if (type === 'error') el.style.background = '#f44336';
        el.textContent = msg;
        document.body.appendChild(el);
        setTimeout(() => el.remove(), 3000);
    }

    function resetFilters() {
        ['inv-style-filter','inv-color-filter','inv-size-filter','inv-alert-filter'].forEach(id => {
            const el = document.getElementById(id);
            if (el) el.value = '';
        });
        const kw = document.getElementById('inv-keyword');
        if (kw) kw.value = '';
        currentPage = 1;
        loadList();
    }

    // Filter options
    async function loadFilterOptions() {
        try {
            const data = await api('/api/inventory/filter-options');
            populateSelect('inv-style-filter', data.styles || [], '全部款式');
            populateSelect('inv-color-filter', data.colors || [], '全部颜色');
            populateSelect('inv-size-filter', data.sizes || [], '全部尺码');
        } catch(e) {}
    }

    function populateSelect(id, items, allLabel) {
        const sel = document.getElementById(id);
        if (!sel) return;
        sel.innerHTML = '<option value="">' + allLabel + '</option>';
        items.forEach(v => {
            sel.innerHTML += '<option value="' + esc(v) + '">' + esc(v) + '</option>';
        });
    }

    // Summary
    async function loadSummary() {
        try {
            const data = await api('/api/inventory/summary');
            const container = document.getElementById('inv-summary');
            container.innerHTML = `
                <div class="kpi-card"><div class="kpi-value">${data.total_skus}</div><div class="kpi-label">SKU 总数</div></div>
                <div class="kpi-card"><div class="kpi-value" style="color:#2196F3">${data.total_production || 0}</div><div class="kpi-label">生产中</div></div>
                <div class="kpi-card"><div class="kpi-value" style="color:#4caf50">${data.total_on_hand}</div><div class="kpi-label">仓库库存</div></div>
                <div class="kpi-card"><div class="kpi-value" style="color:#ff9800">${data.low_count}</div><div class="kpi-label">低库存</div></div>
                <div class="kpi-card"><div class="kpi-value" style="color:#f44336">${data.out_count}</div><div class="kpi-label">缺货</div></div>
                <div class="kpi-card"><div class="kpi-value">${data.pending_count}</div><div class="kpi-label">待登记</div></div>
            `;
        } catch(e) {}
    }

    // List
    function collectFilterParams() {
        const params = [];
        const kw = (document.getElementById('inv-keyword') || {}).value || '';
        const style = (document.getElementById('inv-style-filter') || {}).value || '';
        const color = (document.getElementById('inv-color-filter') || {}).value || '';
        const size = (document.getElementById('inv-size-filter') || {}).value || '';
        const alert = (document.getElementById('inv-alert-filter') || {}).value || '';
        if (kw) params.push('keyword=' + encodeURIComponent(kw));
        if (style) params.push('style=' + encodeURIComponent(style));
        if (color) params.push('color=' + encodeURIComponent(color));
        if (size) params.push('size=' + encodeURIComponent(size));
        if (alert) params.push('alert_level=' + alert);
        return params;
    }

    async function loadList() {
        const params = collectFilterParams();
        let url = `/api/inventory/?page=${currentPage}&page_size=${pageSize}`;
        if (params.length) url += '&' + params.join('&');
        try {
            const data = await api(url);
            allItemsCache = data.items || [];
            renderCurrentView();
            renderPagination(data.total, data.page, data.total_pages);
        } catch(e) {}
    }

    function renderCurrentView() {
        const tableView = document.getElementById('inv-table');
        const groupedView = document.getElementById('inv-grouped-view');
        if (viewMode === 'group') {
            tableView.parentElement.style.display = 'none';
            groupedView.classList.remove('hidden');
            renderGroupedView(allItemsCache);
        } else {
            tableView.parentElement.style.display = '';
            groupedView.classList.add('hidden');
            renderTable(allItemsCache);
        }
    }

    // Flat table view
    function renderTable(items) {
        const tbody = document.getElementById('inv-table-body');
        if (!items || !items.length) { tbody.innerHTML = '<tr><td colspan="7" class="inv-empty">暂无数据</td></tr>'; return; }
        tbody.innerHTML = items.map(it => {
            const lvl = it.alert_level || 'normal';
            return `<tr class="inv-row-${lvl}" data-id="${it.id}">
                <td>${esc(it.style)}</td><td>${esc(it.size)}</td>
                <td class="inv-editable" data-field="on_hand_qty" data-val="${it.on_hand_qty}">${it.on_hand_qty}</td>
                <td class="inv-editable" data-field="production_qty" data-val="${it.production_qty||0}">${it.production_qty||0}</td>
                <td class="inv-editable" data-field="threshold" data-val="${it.threshold}">${it.threshold}</td>
                <td><span class="inv-badge inv-badge-${lvl}">${lvl}</span></td>
                <td><button class="btn btn-ghost-sm inv-edit-btn" onclick="InventoryModule.startInlineEdit(this)">编辑</button>
                <button class="btn btn-ghost-sm" onclick="InventoryModule.deleteItem('${it.id}')" style="color:#f44336">删除</button></td>
            </tr>`;
        }).join('');
    }

    // Grouped-by-style view (Excel-style table)
    // Group key = style + color combination, matching the Excel template layout
    function renderGroupedView(items) {
        const container = document.getElementById('inv-grouped-view');
        if (!items || !items.length) { container.innerHTML = '<p class="inv-empty">暂无数据</p>'; return; }

        // Group by style+color combo, display as "K001-HS" matching Excel 款式 column
        const groups = {};
        items.forEach(it => {
            const style = it.style || '';
            const color = it.color || '';
            const key = color ? style + '-' + color : style || '(无款式)';
            if (!groups[key]) groups[key] = [];
            groups[key].push(it);
        });

        const sortedKeys = Object.keys(groups).sort();
        let html = '<table class="inv-excel-table"><thead><tr>' +
            '<th style="min-width:120px">款式/颜色</th>' +
            '<th>尺码</th>' +
            '<th>仓库库存</th>' +
            '<th>生产中</th>' +
            '<th>阈值</th>' +
            '<th>状态</th>' +
            '<th>操作</th>' +
            '</tr></thead><tbody>';

        sortedKeys.forEach(key => {
            const group = groups[key];
            // Sort by size for consistent ordering
            group.sort((a, b) => (a.size || '').localeCompare(b.size || ''));

            group.forEach((it, idx) => {
                const lvl = it.alert_level || 'normal';
                const rowClass = lvl === 'out' ? 'inv-row-out' : lvl === 'low' ? 'inv-row-low' : '';
                html += `<tr class="${rowClass}" data-id="${it.id}">`;
                // Merged style cell — only first row of each group
                if (idx === 0) {
                    html += `<td class="inv-excel-style-cell" rowspan="${group.length}">${esc(key)}</td>`;
                }
                html += `<td>${esc(it.size)}</td>`;
                html += `<td class="inv-editable inv-excel-editable" data-field="on_hand_qty" data-val="${it.on_hand_qty}">${it.on_hand_qty}</td>`;
                html += `<td class="inv-editable inv-excel-editable" data-field="production_qty" data-val="${it.production_qty||0}">${it.production_qty||0}</td>`;
                html += `<td class="inv-editable inv-excel-editable" data-field="threshold" data-val="${it.threshold}">${it.threshold}</td>`;
                html += `<td><span class="inv-excel-status ${lvl}" title="${lvl === 'normal' ? '正常' : lvl === 'low' ? '低库存' : '缺货'}"></span></td>`;
                html += `<td><button class="btn btn-ghost-sm inv-edit-btn" onclick="InventoryModule.startInlineEdit(this)">编辑</button> `;
                html += `<button class="btn btn-ghost-sm" onclick="InventoryModule.deleteItem('${it.id}')" style="color:#f44336">删除</button></td>`;
                html += '</tr>';
            });
        });

        html += '</tbody></table>';
        container.innerHTML = html;
    }

    function renderPagination(total, page, totalPages) {
        const el = document.getElementById('inv-pagination');
        if (totalPages <= 1) { el.innerHTML = ''; return; }
        let html = '';
        if (page > 1) html += `<button class="btn btn-ghost-sm" onclick="InventoryModule.goPage(${page-1})">上一页</button>`;
        html += `<span style="padding:0 8px">${page} / ${totalPages}</span>`;
        if (page < totalPages) html += `<button class="btn btn-ghost-sm" onclick="InventoryModule.goPage(${page+1})">下一页</button>`;
        el.innerHTML = html;
    }

    function goPage(p) { currentPage = p; loadList(); }

    // Inline edit
    function startInlineEdit(btn) {
        const tr = btn.closest('tr');
        if (!tr) return;
        const id = tr.dataset.id;
        const editables = tr.querySelectorAll('.inv-editable');
        editables.forEach(td => {
            const val = td.dataset.val;
            td.innerHTML = `<input type="number" class="inv-inline-input" value="${val}" min="0">`;
        });
        btn.textContent = '保存';
        btn.classList.remove('inv-edit-btn');
        btn.classList.add('inv-save-btn');
        btn.onclick = function() { saveInlineEdit(this); };
        // Add cancel button
        const cancelBtn = document.createElement('button');
        cancelBtn.className = 'btn btn-ghost-sm inv-cancel-btn';
        cancelBtn.textContent = '取消';
        cancelBtn.onclick = function() { cancelInlineEdit(this); };
        btn.parentNode.insertBefore(cancelBtn, btn.nextSibling);
        // Focus first input
        const firstInput = tr.querySelector('.inv-inline-input');
        if (firstInput) firstInput.focus();
        // Enter to save
        tr.querySelectorAll('.inv-inline-input').forEach(input => {
            input.addEventListener('keydown', function(e) {
                if (e.key === 'Enter') { saveInlineEdit(btn); }
                if (e.key === 'Escape') { cancelInlineEdit(cancelBtn); }
            });
        });
    }

    function saveInlineEdit(btn) {
        const tr = btn.closest('tr');
        if (!tr) return;
        const id = tr.dataset.id;
        const payload = {};
        tr.querySelectorAll('.inv-inline-input').forEach(input => {
            const td = input.closest('td');
            const field = td.dataset.field;
            const val = parseInt(input.value, 10);
            if (!isNaN(val)) payload[field] = val;
        });
        if (!Object.keys(payload).length) { toast('请输入有效数字'); return; }
        api(`/api/inventory/${id}`, {
            method: 'PUT',
            headers: {'Content-Type':'application/json'},
            body: JSON.stringify(payload)
        }).then(() => { toast('更新成功'); loadSummary(); loadList(); }).catch(() => {});
    }

    function cancelInlineEdit(btn) {
        const tr = btn.closest('tr');
        if (!tr) return;
        const editables = tr.querySelectorAll('.inv-editable');
        editables.forEach(td => { td.textContent = td.dataset.val; });
        const editBtn = tr.querySelector('.inv-save-btn');
        if (editBtn) {
            editBtn.textContent = '编辑';
            editBtn.classList.remove('inv-save-btn');
            editBtn.classList.add('inv-edit-btn');
            editBtn.onclick = function() { startInlineEdit(this); };
        }
        btn.remove();
    }

    function editItem(id, qty, threshold) {
        // Legacy fallback - find row and trigger inline edit
        const tr = document.querySelector(`tr[data-id="${id}"]`);
        if (tr) {
            const btn = tr.querySelector('.inv-edit-btn');
            if (btn) { startInlineEdit(btn); return; }
        }
        const newQty = prompt('新库存数量:', qty);
        if (newQty === null) return;
        const newTh = prompt('新阈值:', threshold);
        if (newTh === null) return;
        api(`/api/inventory/${id}`, {
            method: 'PUT',
            headers: {'Content-Type':'application/json'},
            body: JSON.stringify({on_hand_qty: parseInt(newQty,10), threshold: parseInt(newTh,10)})
        }).then(() => { toast('更新成功'); loadSummary(); loadList(); }).catch(() => {});
    }

    function deleteItem(id) {
        if (!confirm('确认删除此库存项？')) return;
        api(`/api/inventory/${id}`, {method:'DELETE'}).then(() => { toast('已删除'); loadSummary(); loadList(); }).catch(() => {});
    }

    // Clear all inventory items with double confirmation
    async function clearAllItems() {
        // Step 1: first confirmation
        const confirmed = confirm('⚠️ 确认清空所有库存项？\n\n此操作将删除所有库存数据，不可恢复！');
        if (!confirmed) return;

        // Step 2: type-to-confirm
        const userInput = prompt('请输入 "确认清空" 以继续执行:');
        if (userInput !== '确认清空') {
            toast('已取消', 'error');
            return;
        }

        try {
            const result = await api('/api/inventory/', {method: 'DELETE'});
            toast(`已清空 ${result.deleted_count || 0} 个库存项`);
            loadSummary();
            loadList();
            loadFilterOptions();
        } catch(e) {}
    }

    // ==================== Create Inventory Item Modal ====================
    function showCreateModal() {
        const overlay = document.getElementById('inv-create-overlay');
        overlay.classList.remove('hidden');
        // Reset form
        ['create-style', 'create-color', 'create-size'].forEach(id => {
            const el = document.getElementById(id);
            if (el) el.value = '';
        });
        ['create-qty', 'create-prod', 'create-threshold'].forEach(id => {
            const el = document.getElementById(id);
            if (el) el.value = '0';
        });
        // Clear errors
        document.querySelectorAll('.inv-create-error').forEach(el => el.classList.add('hidden'));
        // Focus first field
        setTimeout(() => {
            const first = document.getElementById('create-style');
            if (first) first.focus();
        }, 100);
    }

    function closeCreateModal() {
        document.getElementById('inv-create-overlay').classList.add('hidden');
    }

    async function submitCreateItem() {
        const style = (document.getElementById('create-style').value || '').trim();
        const color = (document.getElementById('create-color').value || '').trim();
        const size = (document.getElementById('create-size').value || '').trim();
        const qty = parseInt(document.getElementById('create-qty').value, 10) || 0;
        const prodQty = parseInt(document.getElementById('create-prod').value, 10) || 0;
        const threshold = parseInt(document.getElementById('create-threshold').value, 10) || 0;

        // Validate
        let valid = true;
        if (!style) { showFieldError('create-style-err', '请输入款式'); valid = false; }
        else { hideFieldError('create-style-err'); }
        if (!color) { showFieldError('create-color-err', '请输入颜色'); valid = false; }
        else { hideFieldError('create-color-err'); }
        if (!size) { showFieldError('create-size-err', '请输入尺码'); valid = false; }
        else { hideFieldError('create-size-err'); }
        if (!valid) return;

        try {
            await api('/api/inventory/', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({
                    style, color, size,
                    source_category: 'ALL',
                    on_hand_qty: qty,
                    production_qty: prodQty,
                    threshold,
                    pattern: ''
                })
            });
            toast('创建成功');
            closeCreateModal();
            loadSummary();
            loadList();
            loadFilterOptions();
        } catch(e) {}
    }

    function showFieldError(id, msg) {
        const el = document.getElementById(id);
        if (el) { el.textContent = msg; el.classList.remove('hidden'); }
    }
    function hideFieldError(id) {
        const el = document.getElementById(id);
        if (el) { el.textContent = ''; el.classList.add('hidden'); }
    }

    // Pending
    async function loadPending() {
        try {
            const data = await api('/api/inventory/pending');
            const el = document.getElementById('inv-pending-list');
            if (!data || !data.length) { el.innerHTML = '<p class="inv-empty">暂无待登记 SKU</p>'; return; }
            el.innerHTML = '<table class="data-table"><thead><tr><th>款式</th><th>颜色</th><th>尺码</th><th>累计订单量</th><th>操作</th></tr></thead><tbody>' +
                data.map(p => {
                    const s = p.sku || {};
                    return `<tr><td>${esc(s.style)}</td><td>${esc(s.color)}</td><td>${esc(s.size)}</td><td>${p.accumulated_order_qty||0}</td>
                    <td><button class="btn btn-primary-sm" onclick="InventoryModule.registerPending('${p.id}')">登记</button></td></tr>`;
                }).join('') + '</tbody></table>';
        } catch(e) {}
    }

    function registerPending(id) {
        const qty = parseInt(prompt('初始库存数量:', '0') || '0', 10);
        const th = parseInt(prompt('阈值:', '0') || '0', 10);
        api(`/api/inventory/pending/${id}/register`, {
            method: 'POST',
            headers: {'Content-Type':'application/json'},
            body: JSON.stringify({on_hand_qty: qty, threshold: th})
        }).then(() => { toast('登记成功'); loadPending(); loadSummary(); }).catch(() => {});
    }

    // AI Suggestions
    async function loadAiSuggestions() {
        try {
            const data = await api('/api/inventory/ai-suggestions');
            const el = document.getElementById('inv-ai-list');
            if (!data || !data.length) { el.innerHTML = '<p class="inv-empty">暂无 AI 推断建议</p>'; return; }
            el.innerHTML = '<table class="data-table"><thead><tr><th>原始 SKU</th><th>推断结果</th><th>置信度</th><th>状态</th><th>操作</th></tr></thead><tbody>' +
                data.map(s => {
                    const inf = s.inferred || {};
                    const actions = s.status === 'pending' ?
                        `<button class="btn btn-primary-sm" onclick="InventoryModule.acceptSugg('${s.id}')">接受</button>
                         <button class="btn btn-ghost-sm" onclick="InventoryModule.rejectSugg('${s.id}')">拒绝</button>` : '';
                    return `<tr><td>${esc(s.original_sku_code)} / ${esc(s.original_attribute_set)}</td>
                    <td>${esc(inf.style)}-${esc(inf.color)}-${esc(inf.size)}</td>
                    <td>${(s.confidence*100).toFixed(0)}%</td><td>${s.status}</td><td>${actions}</td></tr>`;
                }).join('') + '</tbody></table>';
        } catch(e) {}
    }

    function acceptSugg(id) {
        api(`/api/inventory/ai-suggestions/${id}/accept`, {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'})
            .then(() => { toast('已接受'); loadAiSuggestions(); }).catch(() => {});
    }
    function rejectSugg(id) {
        api(`/api/inventory/ai-suggestions/${id}/reject`, {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'})
            .then(() => { toast('已拒绝'); loadAiSuggestions(); }).catch(() => {});
    }

    // Audit
    async function loadAudit() {
        try {
            const data = await api('/api/inventory/audit?limit=50');
            const el = document.getElementById('inv-audit-list');
            if (!data.events || !data.events.length) { el.innerHTML = '<p class="inv-empty">暂无审计日志</p>'; return; }
            el.innerHTML = '<table class="data-table"><thead><tr><th>时间</th><th>类型</th><th>操作人</th><th>详情</th><th>操作</th></tr></thead><tbody>' +
                data.events.map(ev => {
                    const ts = new Date(ev.timestamp).toLocaleString();
                    const canReverse = ev.event_type === 'auto_deduct';
                    const action = canReverse ? `<button class="btn btn-ghost-sm" onclick="InventoryModule.reverseEvent('${ev.event_id}')">撤销</button>` : '';
                    return `<tr><td>${ts}</td><td>${ev.event_type}</td><td>${esc(ev.operator)}</td><td>${ev.reason||ev.idempotency_key||''}</td><td>${action}</td></tr>`;
                }).join('') + '</tbody></table>';
        } catch(e) {}
    }

    function reverseEvent(id) {
        if (!confirm('确认撤销此扣减事件？库存将被补回。')) return;
        api(`/api/inventory/audit/${id}`, {method:'DELETE'}).then(() => { toast('已撤销'); loadAudit(); loadSummary(); loadList(); }).catch(() => {});
    }

    // History / Pre-activation
    async function loadHistory() {
        try {
            const data = await api('/api/inventory/pre-activation');
            const el = document.getElementById('inv-history-list');
            if (!data || !data.length) { el.innerHTML = '<p class="inv-empty">暂无历史激活记录</p>'; return; }
            const preFiles = data.filter(f => f.status === 'pre_activation');
            let html = '<table class="data-table"><thead><tr><th>文件名</th><th>日期</th><th>状态</th></tr></thead><tbody>' +
                data.map(f => `<tr><td>${esc(f.filename)}</td><td>${f.source_date||''}</td><td>${f.status}</td></tr>`).join('') +
                '</tbody></table>';
            if (preFiles.length) {
                html += `<button class="btn btn-primary-sm" style="margin-top:1rem" onclick="InventoryModule.applyAllPre()">批量激活 (${preFiles.length} 个文件)</button>`;
            }
            el.innerHTML = html;
        } catch(e) {}
    }

    function applyAllPre() {
        api('/api/inventory/pre-activation').then(data => {
            const filenames = (data||[]).filter(f=>f.status==='pre_activation').map(f=>f.filename);
            if (!filenames.length) { toast('无可激活文件'); return; }
            return api('/api/inventory/pre-activation/apply', {
                method:'POST', headers:{'Content-Type':'application/json'},
                body: JSON.stringify({filenames})
            });
        }).then(r => { if(r) { toast('批量激活完成'); loadHistory(); loadSummary(); loadList(); } }).catch(() => {});
    }

    // Activate
    async function doActivate() {
        if (!confirm('确认启用库存功能？启用后将开始自动扣减。')) return;
        try {
            await api('/api/inventory/activation', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
            toast('库存功能已启用');
            loadSummary();
        } catch(e) {}
    }

    // Settings
    function showSettingsModal() {
        api('/api/inventory/settings').then(s => {
            const th = prompt('默认阈值:', s.default_threshold || 0);
            if (th === null) return;
            return api('/api/inventory/settings', {
                method:'PUT', headers:{'Content-Type':'application/json'},
                body: JSON.stringify({default_threshold: parseInt(th,10)})
            });
        }).then(r => { if(r) toast('设置已更新'); }).catch(() => {});
    }

    // Auto Detect
    let detectData = null;

    async function autoDetect() {
        const modal = document.getElementById('inv-detect-modal');
        const loading = document.getElementById('inv-detect-loading');
        const content = document.getElementById('inv-detect-content');
        const footer = document.getElementById('inv-detect-footer');
        loading.classList.remove('hidden');
        content.classList.add('hidden');
        footer.classList.add('hidden');
        modal.classList.remove('hidden');
        detectData = null;

        try {
            const data = await api('/api/inventory/auto-detect', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: '{}'
            });
            detectData = data;
            loading.classList.add('hidden');
            content.classList.remove('hidden');
            footer.classList.remove('hidden');
            renderDetectResults(data);
        } catch(e) {
            loading.textContent = '扫描失败，请重试';
        }
    }

    function renderDetectResults(data) {
        const summary = document.getElementById('inv-detect-summary');
        const tableWrap = document.getElementById('inv-detect-table-wrap');
        const unident = document.getElementById('inv-detect-unidentified');

        const detected = data.detected || [];
        const existing = data.existing_count || 0;
        const unidTotal = data.unidentified_total || 0;

        summary.innerHTML = `<p>已识别 <strong>${detected.length}</strong> 项新 SKU` +
            (existing > 0 ? `，<strong>${existing}</strong> 项已存在（已跳过）` : '') +
            `</p>`;

        if (!detected.length) {
            tableWrap.innerHTML = '<p class="inv-empty">没有新的 SKU 需要创建</p>';
        } else {
            let html = '<div class="inv-detect-select-all"><label><input type="checkbox" id="inv-detect-checkall" checked> 全选/取消全选</label></div>';
            html += '<div class="table-scroll"><table class="data-table inv-detect-table"><thead><tr>' +
                '<th><input type="checkbox" id="inv-detect-th-check" checked></th>' +
                '<th>款式</th><th>颜色</th><th>尺码</th><th>累计订单量</th>' +
                '<th>库存数量</th><th>阈值</th></tr></thead><tbody>';
            detected.forEach((item, i) => {
                html += `<tr>
                    <td><input type="checkbox" class="inv-detect-cb" data-idx="${i}" checked></td>
                    <td>${esc(item.style)}</td><td>${esc(item.color)}</td><td>${esc(item.size)}</td>
                    <td>${item.order_qty}</td>
                    <td><input type="number" class="inv-detect-input" data-field="qty" data-idx="${i}" value="0" min="0" style="width:60px"></td>
                    <td><input type="number" class="inv-detect-input" data-field="threshold" data-idx="${i}" value="0" min="0" style="width:60px"></td>
                </tr>`;
            });
            html += '</tbody></table></div>';
            tableWrap.innerHTML = html;

            const checkAll = document.getElementById('inv-detect-checkall');
            const thCheck = document.getElementById('inv-detect-th-check');
            const syncCheckAll = () => {
                const cbs = tableWrap.querySelectorAll('.inv-detect-cb');
                const allChecked = Array.from(cbs).every(cb => cb.checked);
                checkAll.checked = allChecked;
                thCheck.checked = allChecked;
            };
            checkAll.addEventListener('change', () => {
                tableWrap.querySelectorAll('.inv-detect-cb').forEach(cb => { cb.checked = checkAll.checked; });
                thCheck.checked = checkAll.checked;
            });
            thCheck.addEventListener('change', () => {
                tableWrap.querySelectorAll('.inv-detect-cb').forEach(cb => { cb.checked = thCheck.checked; });
                checkAll.checked = thCheck.checked;
            });
            tableWrap.addEventListener('change', (e) => {
                if (e.target.classList.contains('inv-detect-cb')) syncCheckAll();
            });
        }

        if (unidTotal > 0) {
            const shown = data.unidentified || [];
            unident.innerHTML = `<p class="inv-detect-unid-hint">另有 <strong>${unidTotal}</strong> 条记录无法识别 SKU，建议在「AI 推断」中处理。</p>` +
                (shown.length ? '<details><summary>查看未识别记录 (前100条)</summary><table class="data-table"><thead><tr><th>SKU Code</th><th>属性</th><th>数量</th></tr></thead><tbody>' +
                shown.map(r => `<tr><td>${esc(r.sku_code)}</td><td>${esc(r.attribute_set)}</td><td>${r.quantity}</td></tr>`).join('') +
                '</tbody></table></details>' : '');
        } else {
            unident.innerHTML = '';
        }
    }

    async function confirmAutoCreate() {
        if (!detectData || !detectData.detected || !detectData.detected.length) return;
        const tableWrap = document.getElementById('inv-detect-table-wrap');
        const cbs = tableWrap.querySelectorAll('.inv-detect-cb:checked');
        if (!cbs.length) { toast('请至少选择一项', 'error'); return; }

        const items = [];
        cbs.forEach(cb => {
            const i = parseInt(cb.dataset.idx, 10);
            const item = detectData.detected[i];
            const qtyInput = tableWrap.querySelector(`.inv-detect-input[data-field="qty"][data-idx="${i}"]`);
            const thInput = tableWrap.querySelector(`.inv-detect-input[data-field="threshold"][data-idx="${i}"]`);
            items.push({
                pattern: item.pattern || '',
                style: item.style || '',
                color: item.color || '',
                size: item.size || '',
                source_category: 'ALL',
                on_hand_qty: parseInt(qtyInput.value, 10) || 0,
                threshold: parseInt(thInput.value, 10) || 0,
            });
        });

        try {
            const result = await api('/api/inventory/auto-create', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({items})
            });
            let msg = `成功创建 ${result.created} 项`;
            if (result.skipped && result.skipped.length) msg += `，跳过 ${result.skipped.length} 项`;
            if (result.errors && result.errors.length) msg += `，${result.errors.length} 项出错`;
            toast(msg);
            closeDetectModal();
            loadSummary();
            loadList();
        } catch(e) {}
    }

    function closeDetectModal() {
        document.getElementById('inv-detect-modal').classList.add('hidden');
        detectData = null;
    }

    // AI Table Import
    let importData = null;

    function showImportModal() {
        const modal = document.getElementById('inv-import-modal');
        if (modal) {
            modal.classList.remove('hidden');
            document.getElementById('inv-import-upload').classList.remove('hidden');
            document.getElementById('inv-import-loading').classList.add('hidden');
            document.getElementById('inv-import-preview').classList.add('hidden');
            document.getElementById('inv-import-footer').classList.add('hidden');
            document.getElementById('inv-import-file').value = '';
            importData = null;
        }
    }

    function closeImportModal() {
        const modal = document.getElementById('inv-import-modal');
        if (modal) modal.classList.add('hidden');
        importData = null;
    }

    async function parseImportFile() {
        const fileInput = document.getElementById('inv-import-file');
        if (!fileInput.files.length) { toast('请选择文件', 'error'); return; }

        const formData = new FormData();
        formData.append('file', fileInput.files[0]);

        document.getElementById('inv-import-loading').classList.remove('hidden');
        document.getElementById('inv-import-upload').classList.add('hidden');

        try {
            const res = await fetch('/api/inventory/table-import/parse', { method: 'POST', body: formData });
            const data = await res.json();
            if (!res.ok && data.error) {
                toast(data.error.message || '识别失败', 'error');
                document.getElementById('inv-import-loading').classList.add('hidden');
                document.getElementById('inv-import-upload').classList.remove('hidden');
                return;
            }
            importData = data;
            document.getElementById('inv-import-loading').classList.add('hidden');
            document.getElementById('inv-import-preview').classList.remove('hidden');
            document.getElementById('inv-import-footer').classList.remove('hidden');
            renderImportPreview(data);
        } catch(e) {
            toast('识别失败，请重试', 'error');
            document.getElementById('inv-import-loading').classList.add('hidden');
            document.getElementById('inv-import-upload').classList.remove('hidden');
        }
    }

    function renderImportPreview(data) {
        const el = document.getElementById('inv-import-preview-content');
        const rows = data.rows || [];
        let html = '<div style="margin-bottom:12px">识别到 <strong>' + rows.length + '</strong> 条记录';
        if (data.confidence != null) html += ' (置信度: ' + (data.confidence * 100).toFixed(0) + '%)';
        html += '</div>';
        if (data.notes) html += '<p style="color:#ff9800;font-size:13px;margin-bottom:8px">' + esc(data.notes) + '</p>';
        html += '<div class="table-scroll"><table class="data-table"><thead><tr><th>款号</th><th>款式</th><th>颜色</th><th>尺码</th><th>生产中</th><th>仓库库存</th></tr></thead><tbody>';
        rows.forEach(function(r) {
            html += '<tr><td>' + esc(r.pattern||'') + '</td><td>' + esc(r.style||'') + '</td><td>' + esc(r.color||'') + '</td><td>' + esc(r.size||'') + '</td><td>' + (r.production_qty||0) + '</td><td>' + (r.warehouse_qty||0) + '</td></tr>';
        });
        html += '</tbody></table></div>';
        if (!rows.length) html = '<p style="text-align:center;color:#999;padding:2rem">未识别到数据，请检查文件内容</p>';
        el.innerHTML = html;
    }

    async function confirmImport() {
        if (!importData || !importData.rows || !importData.rows.length) return;
        const mode = document.getElementById('inv-import-mode').value;
        try {
            const result = await api('/api/inventory/table-import/apply', {
                method: 'POST',
                headers: {'Content-Type':'application/json'},
                body: JSON.stringify({items: importData.rows, mode: mode})
            });
            toast('导入完成：更新 ' + (result.updated||0) + ' 项，新建 ' + (result.created||0) + ' 项');
            closeImportModal();
            loadSummary();
            loadList();
            loadFilterOptions();
        } catch(e) {}
    }

    function esc(s) { if (!s) return ''; const d = document.createElement('div'); d.textContent = s; return d.innerHTML; }

    // Upload toast hook
    function checkUploadInventory(results) {
        if (!results || !results.length) return;
        const applied = results.filter(r => r.status === 'APPLIED');
        if (applied.length) {
            toast(`库存已扣减 ${applied.length} 个文件`);
            if (initialized) { loadSummary(); loadList(); }
        }
    }

    return {
        init, goPage, editItem, deleteItem, clearAllItems, registerPending,
        acceptSugg, rejectSugg, reverseEvent, applyAllPre,
        autoDetect, confirmAutoCreate, closeDetectModal,
        resetFilters, checkUploadInventory,
        startInlineEdit, saveInlineEdit, cancelInlineEdit,
        showImportModal, closeImportModal, parseImportFile, confirmImport,
        showCreateModal, closeCreateModal
    };
})();

// Auto-init when inventory tab is clicked
document.addEventListener('DOMContentLoaded', function() {
    document.querySelectorAll('.nav-tab').forEach(tab => {
        tab.addEventListener('click', function() {
            if (this.dataset.tab === 'inventory') {
                setTimeout(() => InventoryModule.init(), 50);
            }
        });
    });
});
