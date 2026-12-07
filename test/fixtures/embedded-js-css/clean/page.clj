(ns page)
(defn view []
  [:main
   [:link {:rel "stylesheet" :href "/page.css"}]
   [:script {:src "/js/page.js"}]
   [:button {:data-on-click "@post('/x')"
             "data-on-load" "document.querySelector('.notice')"
             :data-signals "{ready: window.ready}"} "Save"]])
