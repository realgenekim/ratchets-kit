(ns ratchets.main
  (:refer-clojure :exclude [run!])
  (:require [clojure.edn :as edn]
            [clojure.java.io :as io])
  (:import [java.security MessageDigest]
           [java.nio.file Files]
           [java.nio.file.attribute FileAttribute]))

(def fix-line "run: clojure -M:ratchets install-tools")
(defn resource [name] (io/resource (str "ratchets/" name)))
(defn run! [args env]
  (let [builder (doto (ProcessBuilder. ^java.util.List (vec args)) (.inheritIO))]
    (.putAll (.environment builder) env)
    (.waitFor (.start builder))))
(defn cache-path []
  (let [bytes (.digest (MessageDigest/getInstance "SHA-256") (.getBytes (slurp (resource "tools.edn")) "UTF-8"))
        hash (apply str (map #(format "%02x" (bit-and 255 %)) bytes))]
    (str (System/getenv "HOME") "/.cache/ratchets-kit/" (subs hash 0 12))))
(defn provenance? [venv tools]
  (let [code (str "import importlib.metadata as m,json; "
                  (apply str (for [name [:crapper :dryer]]
                               (str "assert json.loads(m.distribution('" (clojure.core/name name)
                                    "').read_text('direct_url.json'))['vcs_info']['commit_id']=='"
                                    (get-in tools [name :git/sha]) "'; "))))
        builder (doto (ProcessBuilder. ^java.util.List [(str venv "/bin/python") "-c" code])
                  (.redirectOutput java.lang.ProcessBuilder$Redirect/DISCARD)
                  (.redirectError java.lang.ProcessBuilder$Redirect/DISCARD))]
    (and (every? #(.isFile (io/file venv "bin" %)) ["crapper" "dryer"])
         (zero? (.waitFor (.start builder))))))
(defn install! [venv tools]
  (io/make-parents (str venv "/placeholder"))
  (when-not (.exists (io/file venv "bin/python"))
    (when-not (zero? (run! ["python3" "-m" "venv" venv] {}))
      (when-not (zero? (run! ["python3" "-m" "venv" "--without-pip" venv] {}))
        (throw (ex-info "venv creation failed" {})))))
  (if (try (provenance? venv tools) (catch Exception _ false))
    0
    (let [pins (concat (:pip tools)
                       (for [name [:crapper :dryer]]
                         (str "git+" (get-in tools [name :git/url]) "@" (get-in tools [name :git/sha]))))]
      (run! (concat ["pip" "--python" (str venv "/bin/python") "install"] pins) {}))))
(defn -main [& args]
  (let [[requested & rest-args] args
        ;; :check is convenient for checking this checkout and installing its tools.
        [command options] (if (and (= requested "check") (= (first rest-args) "install-tools"))
                            ["install-tools" (next rest-args)] [requested rest-args])
        tools (edn/read-string (slurp (resource "tools.edn")))
        venv (cache-path)]
    (try
      (System/exit
       (case command
         "explain" (do (print (slurp (resource "catalog.edn"))) 0)
         "install-tools" (install! venv tools)
         (if (#{"check" "update"} command)
           (if (and (.isFile (io/file venv "bin/python"))
                    (try (provenance? venv tools) (catch Exception _ false)))
             (let [dir (.toFile (Files/createTempDirectory (java.nio.file.Paths/get "/var/tmp/forge" (make-array String 0)) "ratchets-launch-" (make-array FileAttribute 0)))
                   driver (io/file dir "driver/ratchet.py")
                   reader (io/file dir "driver/embedded_js_css.clj")
                   manifest (io/file dir "tools.edn")]
               (try
                 (io/make-parents driver)
                 (spit driver (slurp (resource "driver/ratchet.py")))
                 (spit reader (slurp (resource "driver/embedded_js_css.clj")))
                 (spit manifest (slurp (resource "tools.edn")))
                 (run! (concat [(str venv "/bin/python") (str driver) command "--root" (System/getProperty "user.dir")] options)
                       {"CRAPPER" (str venv "/bin/crapper") "DRYER" (str venv "/bin/dryer")})
                 (finally (doseq [f (reverse (file-seq dir))] (io/delete-file f true)))))
             (do (println fix-line) 1))
           (do (binding [*out* *err*] (println "usage: check | update | install-tools | explain")) 2))))
      (catch Exception _ (println fix-line) (System/exit 1)))))
